/**
 * @fileoverview The app's WebSocket connections to the backend.
 *
 * This file and backendApi.ts are the only places the app may open a
 * WebSocket or call `fetch` (an ESLint rule enforces it). `socketClient`
 * keeps the `/ws/events` connection open and turns its messages into events.
 * `openTerminalSocket` opens the plain Python terminal's `/ws/terminal`
 * connection. `rpcSocket` keeps the `/ws/rpc` connection open and carries
 * app requests, which `callBackend` sends over it when it is open.
 */

import { EventEmitter } from 'events';
import { getBackendBase, resetSessionToken, withSessionToken } from '../services/backendApi';
import { BackendError } from '../services/backendError';
import { BACKEND_ROUTES } from '../types/backendTypes';

/**
 * Builds the `ws://` address of a backend WebSocket route.
 * @param path The route's path, from `BACKEND_ROUTES`.
 * @return The full address, without the session token.
 */
function backendSocketUrl(path: string): string {
    return getBackendBase().replace(/^http/, 'ws').replace(/\/$/, '') + path;
}

class SocketClient extends EventEmitter {
    private socket: WebSocket | null = null;
    private reconnectTimer: any = null;
    private pingInterval: any = null;
    /** True between a 'connected' event and the matching 'disconnected' event. */
    private announcedConnected = false;

    constructor() {
        super();
    }

    private getWsUrl(): string {
        return backendSocketUrl(BACKEND_ROUTES.eventsSocket);
    }

    /**
     * Tells whether the event socket is open right now.
     * @return True if the socket exists and is open.
     */
    public isConnected(): boolean {
        return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
    }

    /** Emits 'disconnected' once, and only if 'connected' was announced first. */
    private announceDisconnected(): void {
        if (!this.announcedConnected) return;
        this.announcedConnected = false;
        this.emit('disconnected');
    }

    public async connect() {
        if (this.socket && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)) {
            return;
        }

        try {
            // The backend rejects handshakes without the session token, so it
            // must be resolved before the socket is opened.
            const url = await withSessionToken(this.getWsUrl());

            // Re-check: an await point means another connect() may have raced
            // us to an open socket while the token was being fetched.
            if (this.socket && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)) {
                return;
            }

            this.socket = new WebSocket(url);
            let hasOpened = false;

            this.socket.onopen = () => {
                hasOpened = true;
                console.log("[Socket] Connected");
                this.announcedConnected = true;
                this.emit('connected');
                if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
                this.startHeartbeat();
            };

            this.socket.onmessage = (event) => {
                try {
                    const data = JSON.parse(event.data);
                    if (data.type === 'UI_EVENT') {
                        this.emit('action', data.action, data.payload);
                    }
                } catch (e) {
                    console.error("[Socket] Failed to parse message:", e);
                }
            };

            this.socket.onclose = () => {
                console.debug("[Socket] Disconnected");
                // Closing without ever opening means the handshake was refused,
                // most likely because the backend restarted and now holds a
                // different session token. Drop the cached one so the next
                // attempt fetches the current token instead of retrying a dead one.
                if (!hasOpened) resetSessionToken();
                this.cleanup();
                this.announceDisconnected();
                this.scheduleReconnect();
            };

            this.socket.onerror = () => {
                // A failed attempt is normal while the backend restarts. The
                // close event that follows reports it and schedules a retry.
                console.debug("[Socket] Connection attempt failed; will retry");
            };

        } catch (e) {
            // Not an error: the backend is simply not reachable yet.
            console.debug("[Socket] Connection failed; will retry:", e);
            this.announceDisconnected();
            this.scheduleReconnect();
        }
    }

    private startHeartbeat() {
        if (this.pingInterval) clearInterval(this.pingInterval);
        this.pingInterval = setInterval(() => {
            if (this.socket && this.socket.readyState === WebSocket.OPEN) {
                this.socket.send('ping');
            }
        }, 30000); // 30s heartbeat
    }

    private cleanup() {
        if (this.pingInterval) {
            clearInterval(this.pingInterval);
            this.pingInterval = null;
        }
    }

    private scheduleReconnect() {
        this.cleanup();
        if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
        this.reconnectTimer = setTimeout(() => {
            console.log("[Socket] Reconnecting...");
            this.connect();
        }, 5000);
    }
}

export const socketClient = new SocketClient();

/** One call waiting for its reply on the request socket. */
interface PendingRpcCall {
    resolve: (data: unknown) => void;
    reject: (error: unknown) => void;
}

/** A call sent over the request socket. */
export interface RpcSocketCall {
    /** Settles with the result data, or rejects with a `BackendError`. */
    promise: Promise<unknown>;
    /** Stops waiting for the reply. A reply that arrives later is dropped. */
    cancel: () => void;
}

/**
 * The `/ws/rpc` connection that carries app requests.
 *
 * A browser sends only 6 HTTP requests at a time to one host, so a slow call
 * can make quick calls wait. Calls on this socket have no such limit. The
 * app sends `{id, method, params}` and the backend answers `{id, result}` or
 * `{id, error}`, in any order. When the socket is not open, `callBackend`
 * sends the call over HTTP instead.
 */
class RpcSocket {
    private socket: WebSocket | null = null;
    private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    private pingInterval: ReturnType<typeof setInterval> | null = null;
    private nextCallId = 1;
    private readonly pending = new Map<number, PendingRpcCall>();

    /**
     * Tells whether calls can be sent over the socket right now.
     * @return True if the socket is open.
     */
    public isOpen(): boolean {
        return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
    }

    /**
     * Sends one call and waits for its reply.
     * @param method The RPC method name.
     * @param params The parameters of the call.
     * @return The pending call, and a function that stops waiting for it.
     */
    public call(method: string, params: unknown): RpcSocketCall {
        const id = this.nextCallId++;
        const promise = new Promise<unknown>((resolve, reject) => {
            this.pending.set(id, { resolve, reject });
            try {
                this.socket?.send(JSON.stringify({ id, method, params }));
            } catch (error) {
                this.pending.delete(id);
                reject(error);
            }
        });
        return { promise, cancel: () => { this.pending.delete(id); } };
    }

    /** Opens the socket if it is not open or opening. Does nothing otherwise. */
    public async connect(): Promise<void> {
        if (this.isActive()) return;
        try {
            // The backend refuses a handshake without the session token.
            const url = await withSessionToken(backendSocketUrl(BACKEND_ROUTES.rpcSocket));
            if (this.isActive()) return;

            const socket = new WebSocket(url);
            this.socket = socket;
            let hasOpened = false;

            socket.onopen = () => {
                hasOpened = true;
                if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
                this.startHeartbeat();
            };
            socket.onmessage = (event) => this.handleMessage(event.data);
            socket.onclose = () => {
                // Closing without opening means the handshake was refused,
                // most likely a new session token after a backend restart.
                if (!hasOpened) resetSessionToken();
                this.stopHeartbeat();
                if (this.socket === socket) this.socket = null;
                this.failPending();
                this.scheduleReconnect();
            };
            socket.onerror = () => {
                // Normal while the backend restarts; the close event retries.
                console.debug('[RpcSocket] Connection attempt failed; will retry');
            };
        } catch (error) {
            console.debug('[RpcSocket] Connection failed; will retry:', error);
            this.scheduleReconnect();
        }
    }

    /** True while a socket is open or still opening. */
    private isActive(): boolean {
        return this.socket !== null
            && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING);
    }

    /**
     * Hands a reply to the call it answers. A reply for a call that was
     * cancelled or timed out is dropped.
     * @param text The message text from the backend.
     */
    private handleMessage(text: unknown): void {
        let reply: any;
        try {
            reply = JSON.parse(String(text));
        } catch {
            return;
        }
        const call = this.pending.get(reply?.id);
        if (!call) return;
        this.pending.delete(reply.id);
        if (reply.error) {
            call.reject(new BackendError({
                code: reply.error.code ?? 'internal',
                message: reply.error.message ?? 'RPC error',
                details: reply.error.details,
                retryable: reply.error.retryable,
                requestId: reply.error.requestId,
                report: reply.error.report,
            }));
        } else {
            call.resolve(reply.result);
        }
    }

    /** Rejects every waiting call because the socket closed. */
    private failPending(): void {
        const waiting = [...this.pending.values()];
        this.pending.clear();
        // A TypeError is how `fetch` reports a lost connection, so the
        // retry and quiet-failure rules treat both the same way.
        for (const call of waiting) call.reject(new TypeError('RPC socket closed: failed to fetch'));
    }

    private startHeartbeat(): void {
        this.stopHeartbeat();
        this.pingInterval = setInterval(() => {
            if (this.isOpen()) this.socket?.send('ping');
        }, 30000);
    }

    private stopHeartbeat(): void {
        if (this.pingInterval) clearInterval(this.pingInterval);
        this.pingInterval = null;
    }

    private scheduleReconnect(): void {
        if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
        this.reconnectTimer = setTimeout(() => { void this.connect(); }, 5000);
    }
}

export const rpcSocket = new RpcSocket();

/** What the terminal screen does when its socket opens, gets text, or closes. */
export interface TerminalSocketHandlers {
    /** Called once the connection is open. */
    onOpen: () => void;
    /** Called with each text message the backend sends. */
    onMessage: (text: string) => void;
    /** Called when the connection closes, with the WebSocket close code. */
    onClose: (code: number) => void;
    /** Called on a connection error, but not while the socket is closing. */
    onError: () => void;
}

/** An open terminal connection. */
export interface TerminalSocket {
    /**
     * Sends a line of Python to the backend.
     * @return False if the connection is not open, so nothing was sent.
     */
    send: (text: string) => boolean;
    /** Closes the connection and stops calling the handlers. */
    close: () => void;
}

/**
 * Opens the plain Python terminal's WebSocket (`/ws/terminal`).
 *
 * The session token is added to the address first, because the backend
 * refuses a handshake without it.
 * @param handlers What to do when the socket opens, gets text, or closes.
 * @param isCancelled Checked after the token is looked up; when it returns
 *     true, no socket is opened and `null` is returned.
 * @return The open connection, or `null` if it was cancelled.
 */
export async function openTerminalSocket(
    handlers: TerminalSocketHandlers,
    isCancelled: () => boolean = () => false,
): Promise<TerminalSocket | null> {
    const url = await withSessionToken(backendSocketUrl(BACKEND_ROUTES.terminalSocket));
    if (isCancelled()) return null;

    const ws = new WebSocket(url);
    ws.onopen = () => handlers.onOpen();
    ws.onmessage = (event) => handlers.onMessage(event.data);
    ws.onclose = (event) => handlers.onClose(event.code);
    ws.onerror = () => {
        if (ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) {
            return;
        }
        handlers.onError();
    };

    return {
        send: (text: string) => {
            if (ws.readyState !== WebSocket.OPEN) return false;
            ws.send(text);
            return true;
        },
        close: () => {
            ws.onopen = null;
            ws.onmessage = null;
            ws.onclose = null;
            ws.onerror = null;
            if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
                ws.close();
            }
        },
    };
}

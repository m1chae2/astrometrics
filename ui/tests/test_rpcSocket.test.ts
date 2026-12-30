/**
 * @fileoverview Tests that `callBackend` sends calls over the `/ws/rpc` socket
 * when it is open, and over HTTP when it is not, and that it tells the backend
 * about a call nobody waits for. A fake WebSocket stands in for the backend.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { callBackend, BackendError } from '../common/services/backendApi';
import { rpcSocket } from '../common/utils/socketClient';

/** A stand-in WebSocket that records what the app sends and lets the test reply. */
class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static instances: FakeWebSocket[] = [];

  readyState = FakeWebSocket.CONNECTING;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: ((error: unknown) => void) | null = null;

  constructor(public url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(text: string): void {
    this.sent.push(text);
  }

  close(): void {}

  /** Opens the connection, as the browser does after the handshake. */
  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }

  /** Sends a reply from the backend to the app. */
  reply(message: unknown): void {
    this.onmessage?.({ data: JSON.stringify(message) });
  }

  /** The calls the app sent, as objects (pings and cancels are left out). */
  calls(): Array<{ id: number; method: string; params: unknown }> {
    return this.messages().filter((message) => message.method);
  }

  /** The ids of the calls the app said it no longer waits for. */
  cancels(): number[] {
    return this.messages().filter((message) => 'cancel' in message).map((message) => message.cancel);
  }

  /** Every message the app sent except the keep-alive ping. */
  private messages(): any[] {
    return this.sent.filter((text) => text !== 'ping').map((text) => JSON.parse(text));
  }
}

/** Forgets the shared socket's connection and timers between tests. */
function resetRpcSocket(): void {
  const socket = rpcSocket as any;
  clearTimeout(socket.reconnectTimer);
  clearInterval(socket.pingInterval);
  socket.reconnectTimer = null;
  socket.pingInterval = null;
  socket.socket = null;
  socket.pending.clear();
}

/** Lets pending promise callbacks run. */
async function flushPromises(): Promise<void> {
  await vi.advanceTimersByTimeAsync(0);
}

describe('callBackend over the request socket', () => {
  const originalFetch = globalThis.fetch;
  const originalWebSocket = globalThis.WebSocket;
  let httpCalls: string[];

  beforeEach(() => {
    vi.useFakeTimers();
    resetRpcSocket();
    FakeWebSocket.instances = [];
    httpCalls = [];
    globalThis.WebSocket = FakeWebSocket as any;
    globalThis.fetch = vi.fn(async (url: string) => {
      httpCalls.push(String(url));
      if (String(url).includes('session-token')) {
        return { ok: true, json: async () => ({ token: 'tok' }) };
      }
      return {
        ok: true,
        json: async () => ({ jsonrpc: '2.0', result: { status: 'success', data: 'from-http' }, id: '1' }),
      };
    }) as any;
  });

  afterEach(() => {
    resetRpcSocket();
    globalThis.fetch = originalFetch;
    globalThis.WebSocket = originalWebSocket;
    vi.useRealTimers();
  });

  /** Opens the shared socket and returns the fake behind it. */
  async function openSocket(): Promise<FakeWebSocket> {
    void rpcSocket.connect();
    await flushPromises();
    const fake = FakeWebSocket.instances[0];
    fake.open();
    return fake;
  }

  it('connects with the session token', async () => {
    const fake = await openSocket();
    expect(fake.url).toContain('/ws/rpc');
    expect(fake.url).toContain('token=tok');
  });

  it('sends a call over the socket and returns the reply data', async () => {
    const fake = await openSocket();
    const result = callBackend('system:health', {});
    await flushPromises();
    const [call] = fake.calls();
    expect(call.method).toBe('system:health');
    fake.reply({ id: call.id, result: 'from-socket' });
    await expect(result).resolves.toBe('from-socket');
    expect(httpCalls.filter((url) => url.includes('/api/rpc'))).toHaveLength(0);
  });

  it('matches replies to calls by id, in any order', async () => {
    const fake = await openSocket();
    const first = callBackend('system:health', {});
    const second = callBackend('system:health', {});
    await flushPromises();
    const [a, b] = fake.calls();
    fake.reply({ id: b.id, result: 'second' });
    fake.reply({ id: a.id, result: 'first' });
    await expect(first).resolves.toBe('first');
    await expect(second).resolves.toBe('second');
  });

  it('rejects with a BackendError when the reply holds an error', async () => {
    const fake = await openSocket();
    const result = callBackend('system:health', {}, { silent: true });
    const assertion = expect(result).rejects.toMatchObject({ code: 'not_found', message: 'gone' });
    await flushPromises();
    fake.reply({ id: fake.calls()[0].id, error: { code: 'not_found', message: 'gone' } });
    await assertion;
    await result.catch((error) => expect(error).toBeInstanceOf(BackendError));
  });

  it('uses HTTP while the socket is not open', async () => {
    const result = await callBackend('system:health', {});
    expect(result).toBe('from-http');
    expect(httpCalls.some((url) => url.includes('/api/rpc'))).toBe(true);
  });

  it('stops waiting when the call is cancelled, and drops the late reply', async () => {
    const fake = await openSocket();
    const controller = new AbortController();
    const result = callBackend('system:health', {}, { signal: controller.signal });
    const assertion = expect(result).rejects.toMatchObject({ name: 'AbortError' });
    await flushPromises();
    const [call] = fake.calls();
    controller.abort();
    await assertion;
    expect(fake.cancels()).toEqual([call.id]);
    expect(() => fake.reply({ id: call.id, result: 'late' })).not.toThrow();
  });

  it('rejects with a timeout error when no reply comes in time', async () => {
    const fake = await openSocket();
    const result = callBackend('system:health', {}, { timeoutMs: 1000, silent: true });
    const assertion = expect(result).rejects.toThrow('Request timed out for system:health');
    await flushPromises();
    await vi.advanceTimersByTimeAsync(1000);
    await assertion;
    expect(fake.calls()).toHaveLength(1);
    expect(fake.cancels()).toEqual([fake.calls()[0].id]);
  });

  it('keeps a shared read while a caller still waits, and cancels it when all gave up', async () => {
    const fake = await openSocket();
    const first = new AbortController();
    const second = new AbortController();
    const calls = [first, second].map((controller) =>
      callBackend('planetarium:get_counts', {}, { signal: controller.signal }));
    const assertions = calls.map((call) => expect(call).rejects.toMatchObject({ name: 'AbortError' }));
    await flushPromises();
    expect(fake.calls()).toHaveLength(1);

    first.abort();
    await flushPromises();
    expect(fake.cancels()).toEqual([]);

    second.abort();
    await flushPromises();
    expect(fake.cancels()).toEqual([fake.calls()[0].id]);
    await Promise.all(assertions);

    // The next caller sends its own request.
    void callBackend('planetarium:get_counts', {});
    await flushPromises();
    expect(fake.calls()).toHaveLength(2);
    fake.reply({ id: fake.calls()[1].id, result: {} });
  });

  it('keeps the request of a caller that asks again at once', async () => {
    const fake = await openSocket();
    const controller = new AbortController();
    const gone = expect(callBackend('planetarium:get_counts', {}, { signal: controller.signal }))
      .rejects.toMatchObject({ name: 'AbortError' });
    await flushPromises();
    controller.abort();
    const again = callBackend('planetarium:get_counts', {});
    await flushPromises();
    expect(fake.calls()).toHaveLength(1);
    expect(fake.cancels()).toEqual([]);
    fake.reply({ id: fake.calls()[0].id, result: 'counts' });
    await expect(again).resolves.toBe('counts');
    await gone;
  });

  it('sends no cancel for a call that was answered', async () => {
    const fake = await openSocket();
    const controller = new AbortController();
    const result = callBackend('system:health', {}, { signal: controller.signal });
    await flushPromises();
    fake.reply({ id: fake.calls()[0].id, result: 'done' });
    await expect(result).resolves.toBe('done');
    controller.abort();
    await flushPromises();
    expect(fake.cancels()).toEqual([]);
  });
});

// Purpose: Gather what the two screens show and carry out what the user asks.
package org.astrometrics.remote.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountStatus
import org.astrometrics.remote.press.Arrow
import org.astrometrics.remote.service.MonitorService
import org.astrometrics.remote.service.MountService
import org.astrometrics.remote.telescopes.AppSettings
import org.astrometrics.remote.telescopes.ConnectionKind
import org.astrometrics.remote.telescopes.SavedTelescope

/** The saved choice once it is read, which may be null itself. */
private class AutoConnectId(val value: String?)

/** The whole app: theme, the open screen and dialogs. One INDI server or one desktop is connected at a time. */
@Composable
fun RemoteApp(settings: AppSettings, service: MountService?, monitorService: MonitorService?) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val telescopeList by settings.telescopeList.collectAsStateWithLifecycle(initialValue = null)
    val isMaterialStyle by settings.isMaterialStyle.collectAsStateWithLifecycle(initialValue = null)
    val savedAutoConnect by remember { settings.autoConnectId.map { AutoConnectId(it) } }
        .collectAsStateWithLifecycle(initialValue = null)
    val connectedName by remember(service) { service?.telescopeName ?: MutableStateFlow<String?>(null) }
        .collectAsStateWithLifecycle()
    // "key" starts over when the service arrives, so that no frame shows the empty stand-in as news.
    val monitorStatus by key(monitorService) {
        remember { monitorService?.status ?: MutableStateFlow(MonitorStatus()) }.collectAsStateWithLifecycle()
    }
    val watched by key(monitorService) {
        remember { monitorService?.desktop ?: MutableStateFlow<SavedTelescope?>(null) }.collectAsStateWithLifecycle()
    }
    val watchedName = watched?.name
    var chosenTab by rememberSaveable { mutableStateOf(AppTab.CONTROL) }
    var wasDesktopOn by rememberSaveable { mutableStateOf(false) }
    var dialog by rememberSaveable { mutableStateOf<ConnectionDialog?>(null) }
    var dialogEntryId by rememberSaveable { mutableStateOf<String?>(null) }
    var isScanning by rememberSaveable { mutableStateOf(false) }
    // The entry to connect once the permissions are there. Turning the phone meanwhile drops it.
    var pending by remember { mutableStateOf<SavedTelescope?>(null) }
    // From then until the service has taken over, so that nothing is connected twice.
    var isStarting by remember { mutableStateOf(false) }

    // Until the service is bound, as after turning the phone, the tabs stay as they were.
    val isDesktopOn = if (monitorService == null) wasDesktopOn else watchedName != null
    SideEffect { wasDesktopOn = isDesktopOn }
    LaunchedEffect(isDesktopOn, connectedName) { isStarting = false }

    // Nothing is drawn until the saved telescopes and the look have been read.
    val list = telescopeList ?: return
    val isMaterial = isMaterialStyle ?: return
    val autoConnectId = savedAutoConnect ?: return

    // One way to the telescope at a time: the desktop while one is connected, else the saved telescope.
    val controller = if (isDesktopOn) monitorService?.controller else service?.controller
    val status by key(controller) {
        remember { controller?.status ?: MutableStateFlow(MountStatus()) }.collectAsStateWithLifecycle()
    }
    val heldArrow by key(controller) {
        remember { controller?.heldArrow?.held ?: MutableStateFlow<Arrow?>(null) }.collectAsStateWithLifecycle()
    }

    val view = LocalView.current
    val isLinked = status.link == LinkState.CONNECTED
    DisposableEffect(view, isLinked) {
        view.keepScreenOn = isLinked
        onDispose { view.keepScreenOn = false }
    }

    RemoteTheme(
        style = if (isMaterial) AppStyle.MATERIAL else AppStyle.DESKTOP,
        onChangeStyle = { scope.launch { settings.setMaterialStyle(!isMaterial) } },
    ) {
        val startScan = rememberScanStart {
            dialog = null
            isScanning = true
        }
        val permissions = rememberConnectPermissions(settings) {
            val entry = pending
            pending = null
            if (entry != null) {
                isStarting = true
                scope.launch { settings.setAutoConnect(entry.id.takeIf { entry.kind == ConnectionKind.ASTROMETRICS }) }
            }
            when (entry?.kind) {
                ConnectionKind.INDI -> MountService.startConnection(context, entry)
                ConnectionKind.ASTROMETRICS -> {
                    MonitorService.startConnection(context, entry)
                    chosenTab = AppTab.TONIGHT
                }
                null -> Unit
            }
        }
        val connect = { entry: SavedTelescope ->
            pending = entry
            permissions.connect()
        }
        // The camera view takes the whole screen.
        if (isScanning) {
            ScanScreen(
                onFound = { code ->
                    isScanning = false
                    saveScannedDesktop(settings, code, connect)
                },
                onCancel = { isScanning = false },
            )
            return@RemoteTheme
        }

        val tabs = appTabs(isDesktopOn)
        val tab = shownTab(chosenTab, tabs)
        AppFrame(
            tabs = tabs,
            selected = tab,
            onChooseTab = {
                // Leaving the arrows ends a held one at once.
                if (it != AppTab.CONTROL) controller?.releaseHold()
                chosenTab = it
            },
            releaseAll = { controller?.releaseHold() },
            blockPresses = { controller?.heldArrow?.block() },
            unblockPresses = { controller?.heldArrow?.unblock() },
        ) {
            // Saved first, or the desktop would be connected again at once.
            val disconnectDesktop: () -> Unit = {
                scope.launch {
                    settings.setAutoConnect(null)
                    monitorService?.disconnect()
                    chosenTab = AppTab.CONTROL
                }
            }
            val monitorActions = MonitorActions(
                disconnect = disconnectDesktop,
                scanCode = startScan,
            )
            // Until both services are bound it is not known whether something is connected.
            val isKnown = isDesktopOn || (service != null && monitorService != null)
            when {
                !isKnown -> Unit

                !isDesktopOn && connectedName == null -> {
                    // Not while the user is busy with something else, or would have to answer a question first.
                    val desktop = list.desktopToOpen(autoConnectId.value)
                        ?.takeUnless { dialog != null || pending != null || isStarting || permissions.mustAsk() }
                    if (autoConnect(settings, desktop, connect)) return@AppFrame
                    ConnectScreen(
                        entries = list.entries,
                        awaitedId = desktop?.id,
                        isLocalNetworkRefused = permissions.isLocalNetworkRefused,
                        actions = ConnectActions(
                            connect = connect,
                            edit = {
                                dialogEntryId = it.id
                                dialog = ConnectionDialog.EDIT
                            },
                            delete = {
                                dialogEntryId = it.id
                                dialog = ConnectionDialog.DELETE
                            },
                            addServer = { dialog = ConnectionDialog.ADD },
                            scanCode = startScan,
                        ),
                    )
                }

                tab == AppTab.CONTROL -> ControlScreen(
                    state = ControlState(
                        telescopeName = (if (isDesktopOn) watchedName ?: list.chosenDesktop?.name else connectedName).orEmpty(),
                        status = status,
                        heldArrow = heldArrow,
                        isLocalNetworkRefused = permissions.isLocalNetworkRefused,
                        isDesktopOn = isDesktopOn,
                        desktopTelescope = monitorStatus.message?.telescope,
                        session = monitorStatus.message?.session,
                        desktopLink = monitorStatus.link,
                        isDesktopReadable = monitorStatus.isReadable,
                    ),
                    actions = ControlActions(
                        disconnect = {
                            if (isDesktopOn) disconnectDesktop() else service?.disconnect()
                        },
                        scanCode = startScan,
                        press = { controller?.heldArrow?.press(it) },
                        release = { controller?.heldArrow?.release(it) },
                        releaseAll = { controller?.releaseHold() },
                        blockPresses = { controller?.heldArrow?.block() },
                        unblockPresses = { controller?.heldArrow?.unblock() },
                        nudge = { controller?.nudge(it) },
                        stop = { controller?.stopEverything() },
                        setSpeed = { controller?.setSpeed(it) },
                        setMotorPower = { controller?.setMotorPower(it) },
                        setTracking = { controller?.setTracking(it) },
                        setParked = { controller?.setParked(it) },
                        startAlignment = { controller?.startAlignment() },
                        stopAlignment = { controller?.stopAlignment() },
                    ),
                )

                tab == AppTab.PROCESSING -> monitorService?.processing?.collectAsStateWithLifecycle()?.value?.let {
                    ProcessingScreen(
                        topLine = {
                            DesktopTopLine((watchedName ?: list.chosenDesktop?.name).orEmpty(), monitorStatus.link, monitorActions)
                        },
                        status = monitorStatus,
                        processing = it,
                    )
                }

                else -> MonitorScreen(
                    name = (watchedName ?: list.chosenDesktop?.name).orEmpty(),
                    status = monitorStatus,
                    night = monitorService?.night?.collectAsStateWithLifecycle()?.value,
                    failure = status.failure,
                    isLocalNetworkRefused = permissions.isLocalNetworkRefused,
                    actions = monitorActions,
                )
            }
        }

        controller?.let { key(it) { SunDialog(it) } }
        dialog?.let { open ->
            TelescopeDialogs(
                dialog = open,
                entry = list.entries.firstOrNull { it.id == dialogEntryId },
                onAdd = { entry ->
                    scope.launch { settings.save(entry) }
                    connect(entry)
                },
                onChange = { change -> scope.launch { settings.changeTelescopeList(change) } },
                onClose = { dialog = null },
            )
        }
    }
}

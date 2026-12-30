; installer.nsh
; Additions to the Astrometrics Windows installer that electron-builder has no setting for.
; build\windows\electron-builder.yml includes this file. electron-builder runs customInstall after
; it has made the shortcuts, and customUnInstall when the program is removed (also before an
; upgrade installs the new version).
;
; - "Open with Astrometrics" for .fits and .fit files. electron-builder's own file associations
;   would make Astrometrics the default program; Windows leaves that choice to the user, as
;   build\windows\install_desktop_icon.ps1 does.
; - astrometrics:// links open the installed program. The app also registers itself when it
;   starts; the installer adds it so a link works before the first start, and removes it.
;
; It also gives the installer's and the uninstaller's window a black title bar icon.

!define ASTROMETRICS_PROGID "Astrometrics.FITS"

; The title bar of an installer window is white, also when Windows is in dark mode, and the app's
; icon is white too. Only the small icon, the one in the title bar, is replaced here. The taskbar
; and File Explorer keep the icon of the file. installer_window.ico is assets\orbit.ico in black.
!macro useBlackTitleBarIcon
  InitPluginsDir
  File "/oname=$PLUGINSDIR\installer_window.ico" "${BUILD_RESOURCES_DIR}\installer_window.ico"
  ; 49 and 50 are the width and height of a small icon on this screen (SM_CXSMICON, SM_CYSMICON).
  System::Call 'user32::GetSystemMetrics(i 49) i .r1'
  System::Call 'user32::GetSystemMetrics(i 50) i .r2'
  ; An icon (1) read from a file (0x10).
  System::Call 'user32::LoadImage(p 0, t "$PLUGINSDIR\installer_window.ico", i 1, i r1, i r2, i 0x10) p .r0'
  StrCmp $0 0 +2
    SendMessage $HWNDPARENT 0x80 0 $0 ; WM_SETICON, ICON_SMALL
!macroend

; electron-builder compiles the uninstaller on its own, and a function that nothing calls stops the
; build, so each one gets only its own function.
!ifdef BUILD_UNINSTALLER
  !define MUI_CUSTOMFUNCTION_UNGUIINIT un.onAstrometricsWindow
  Function un.onAstrometricsWindow
    !insertmacro useBlackTitleBarIcon
  FunctionEnd
!else
  !define MUI_CUSTOMFUNCTION_GUIINIT onAstrometricsWindow
  Function onAstrometricsWindow
    !insertmacro useBlackTitleBarIcon
  FunctionEnd
!endif

!macro customInstall
  WriteRegStr SHCTX "Software\Classes\${ASTROMETRICS_PROGID}" "" "FITS Image"
  WriteRegStr SHCTX "Software\Classes\${ASTROMETRICS_PROGID}" "FriendlyTypeName" "FITS Image"
  WriteRegStr SHCTX "Software\Classes\${ASTROMETRICS_PROGID}\DefaultIcon" "" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}",0'
  WriteRegStr SHCTX "Software\Classes\${ASTROMETRICS_PROGID}\shell\open" "FriendlyAppName" "Astrometrics"
  WriteRegStr SHCTX "Software\Classes\${ASTROMETRICS_PROGID}\shell\open\command" "" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" "%1"'
  WriteRegStr SHCTX "Software\Classes\.fits\OpenWithProgids" "${ASTROMETRICS_PROGID}" ""
  WriteRegStr SHCTX "Software\Classes\.fit\OpenWithProgids" "${ASTROMETRICS_PROGID}" ""

  WriteRegStr SHCTX "Software\Classes\astrometrics" "" "URL:astrometrics"
  WriteRegStr SHCTX "Software\Classes\astrometrics" "URL Protocol" ""
  WriteRegStr SHCTX "Software\Classes\astrometrics\shell\open\command" "" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" "%1"'

  ; Tells Explorer that file associations changed, so "Open with" shows the entry at once.
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
!macroend

!macro customUnInstall
  DeleteRegKey SHCTX "Software\Classes\${ASTROMETRICS_PROGID}"
  DeleteRegValue SHCTX "Software\Classes\.fits\OpenWithProgids" "${ASTROMETRICS_PROGID}"
  DeleteRegValue SHCTX "Software\Classes\.fit\OpenWithProgids" "${ASTROMETRICS_PROGID}"
  DeleteRegKey SHCTX "Software\Classes\astrometrics"
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
!macroend

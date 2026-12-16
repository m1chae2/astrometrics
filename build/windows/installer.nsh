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

!define ASTROMETRICS_PROGID "Astrometrics.FITS"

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

; Ensure desktop and start menu shortcuts point to the installed GalaxyAI.exe with its embedded icon,
; and remove legacy shortcut names left over from pre-rename installations.
!macro customInstall
  SetOutPath "$INSTDIR"
  Delete "$DESKTOP\galaxy ai.lnk"
  Delete "$DESKTOP\Xingxu AI.lnk"
  Delete "$SMPROGRAMS\galaxy ai.lnk"
  Delete "$SMPROGRAMS\Xingxu AI.lnk"
  CreateShortCut "$DESKTOP\${SHORTCUT_NAME}.lnk" "$INSTDIR\${APP_EXECUTABLE_FILENAME}" "" "$INSTDIR\${APP_EXECUTABLE_FILENAME}" 0
  CreateShortCut "$SMPROGRAMS\${SHORTCUT_NAME}.lnk" "$INSTDIR\${APP_EXECUTABLE_FILENAME}" "" "$INSTDIR\${APP_EXECUTABLE_FILENAME}" 0
  System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, i 0, i 0)'
!macroend

!macro customUnInstall
  Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
  Delete "$DESKTOP\galaxy ai.lnk"
  Delete "$DESKTOP\Xingxu AI.lnk"
  Delete "$SMPROGRAMS\${SHORTCUT_NAME}.lnk"
  Delete "$SMPROGRAMS\galaxy ai.lnk"
  Delete "$SMPROGRAMS\Xingxu AI.lnk"
  System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, i 0, i 0)'
!macroend

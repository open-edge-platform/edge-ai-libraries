; SPDX-FileCopyrightText: (C) 2026 Intel Corporation
; SPDX-License-Identifier: Apache-2.0
;
; NSIS additions for the Chat Q&A Core installer. Adapted from the Smart
; Classroom installer (education-ai-suite/smart-classroom/Windows/ui/build).
;
; The install folder holds only the Electron app, the built UI and the backend
; source. Everything the app creates at run time (Python environment, models,
; uploaded documents, configuration, logs) is under %LOCALAPPDATA%\ChatQnACore,
; so an upgrade never touches it and the uninstaller asks before removing it.

!include nsDialogs.nsh

!define CQ_USER_DATA_DIR "$LOCALAPPDATA\ChatQnACore"

; Sharp text on scaled displays.
!macro customHeader
  ManifestDPIAware true
!macroend

!macro cqUseCurrentUserContext
  ${if} $installMode == "all"
    SetShellVarContext current
  ${endif}
!macroend

!macro cqRestoreContext
  ${if} $installMode == "all"
    SetShellVarContext all
  ${endif}
!macroend

!macro customUnWelcomePage
  !insertmacro MUI_UNPAGE_WELCOME

  Var cqDeleteUserData
  Var cqDeleteUserDataBox

  Function un.cqUninstallOptionsShow
    !insertmacro cqUseCurrentUserContext
    StrCpy $2 "${CQ_USER_DATA_DIR}"
    !insertmacro cqRestoreContext
    ${IfNot} ${FileExists} "$2\*.*"
      Abort
    ${EndIf}

    !insertmacro MUI_HEADER_TEXT "Uninstall Options" "Choose whether to keep your Chat Q&A Core data."
    nsDialogs::Create 1018
    Pop $0
    ${If} $0 == error
      Abort
    ${EndIf}

    ${NSD_CreateLabel} 0 0 100% 24u "The Python environment, downloaded models, uploaded documents, configuration and logs are stored in:"
    Pop $0
    ${NSD_CreateText} 0 28u 100% 12u "$2"
    Pop $0
    SendMessage $0 0x00CF 1 0
    ${NSD_CreateCheckbox} 0 52u 100% 12u "&Delete this data as well (frees roughly 20 GB)"
    Pop $cqDeleteUserDataBox
    ${If} $cqDeleteUserData == ${BST_CHECKED}
      ${NSD_Check} $cqDeleteUserDataBox
    ${EndIf}
    ${NSD_CreateLabel} 0 72u 100% 24u "Leave it unchecked to keep the data for a later installation."
    Pop $0

    nsDialogs::Show
  FunctionEnd

  Function un.cqUninstallOptionsLeave
    ${NSD_GetState} $cqDeleteUserDataBox $cqDeleteUserData
  FunctionEnd

  UninstPage custom un.cqUninstallOptionsShow un.cqUninstallOptionsLeave
!macroend

!macro customUnInstall
  ${ifNot} ${isUpdated}
  ${andIf} $cqDeleteUserData == ${BST_CHECKED}
    !insertmacro cqUseCurrentUserContext
    RMDir /r "${CQ_USER_DATA_DIR}"
    ${if} ${FileExists} "${CQ_USER_DATA_DIR}\*.*"
      MessageBox MB_OK|MB_ICONEXCLAMATION \
        "Some files in ${CQ_USER_DATA_DIR} are in use and were not deleted. Delete the folder manually after restarting Windows." \
        /SD IDOK
    ${endif}
    !insertmacro cqRestoreContext
  ${endIf}
!macroend

; AiFyn MIS installer (WORKPLAN P2-8). Built by installer\build.ps1 (needs installer\build\ from it).
; App:  {app} = %ProgramFiles%\AiFyn\MIS  ->  python\, launcher.py, versions\<version>\ (the app), current.json
; Data: %ProgramData%\AiFyn\MIS\data (AIFYN_DATA_DIR, via install.json) - kept on uninstall unless the user says so.
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{59FF4F2E-0A4B-4730-9EF8-9BC9B2A92017}
AppName=MIS Tool by AiFyn
AppVersion={#AppVersion}
AppPublisher=AiFyn
DefaultDirName={autopf}\AiFyn\MIS
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=AiFyn-MIS-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=MIS Tool by AiFyn
CloseApplications=no

[Types]
Name: "standard"; Description: "Standard"
Name: "custom"; Description: "Custom"; Flags: iscustom

[Components]
Name: "main"; Description: "MIS Tool by AiFyn"; Types: standard custom; Flags: fixed
Name: "voice"; Description: "Voice notes and microphone (downloads about 300 MB)"; Types: custom
Name: "charts"; Description: "Chart pictures in Telegram replies (downloads about 40 MB)"; Types: custom

[Dirs]
Name: "{commonappdata}\AiFyn\MIS\data"

[Files]
Source: "build\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\app\*"; DestDir: "{app}\versions\{#AppVersion}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\launcher.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "build\migrate_old.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "build\register-task.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{commondesktop}\MIS Tool by AiFyn"; Filename: "http://127.0.0.1:8766/v2"

[Run]
; copy data from a 29 Nov install if one is found (copies only; the old folder is never changed)
Filename: "{app}\python\python.exe"; Parameters: """{app}\migrate_old.py"" ""{commonappdata}\AiFyn\MIS\data"""; \
  WorkingDir: "{app}"; Flags: runhidden waituntilterminated; StatusMsg: "Looking for an older MIS install..."
Filename: "{app}\python\python.exe"; Parameters: "-m pip install --no-warn-script-location faster-whisper>=1.0.0"; \
  Components: voice; Flags: runhidden waituntilterminated; StatusMsg: "Installing voice support..."
Filename: "{app}\python\python.exe"; Parameters: "-m pip install --no-warn-script-location matplotlib>=3.8.0"; \
  Components: charts; Flags: runhidden waituntilterminated; StatusMsg: "Installing chart support..."
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\register-task.ps1"" -AppDir ""{app}"""; \
  Flags: runhidden waituntilterminated; StatusMsg: "Starting the MIS..."
Filename: "http://127.0.0.1:8766/v2"; Description: "Open the MIS now"; Flags: postinstall shellexec nowait skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\register-task.ps1"" -AppDir ""{app}"" -Remove"; \
  Flags: runhidden waituntilterminated; RunOnceId: "RemoveTask"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\versions"
Type: files; Name: "{app}\current.json"
Type: files; Name: "{app}\install.json"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Rc: Integer;
begin
  { upgrade: stop the running MIS (only processes from this install folder) so its files can be replaced }
  if FileExists(ExpandConstant('{app}\register-task.ps1')) then
    Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\register-task.ps1') +
         '" -AppDir "' + ExpandConstant('{app}') + '" -Stop', '', SW_HIDE, ewWaitUntilTerminated, Rc);
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  DataDir, Json: String;
begin
  if CurStep = ssPostInstall then
  begin
    DataDir := ExpandConstant('{commonappdata}\AiFyn\MIS\data');
    StringChangeEx(DataDir, '\', '\\', True);
    Json := '{"data_dir": "' + DataDir + '"}';
    SaveStringToFile(ExpandConstant('{app}\install.json'), Json, False);
    { the installer is trusted: it switches straight to its own version; the old one stays as "previous" }
    Json := '{"current": "{#AppVersion}", "channel": "stable"}';
    if not FileExists(ExpandConstant('{app}\current.json')) then
      SaveStringToFile(ExpandConstant('{app}\current.json'), Json, False)
    else
      SaveStringToFile(ExpandConstant('{app}\current.json'), '{"current": "{#AppVersion}", "pending": null, "channel": "stable"}', False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { keep the data unless the user says so; a silent uninstall always keeps it }
    if SuppressibleMsgBox('Also remove your data (the copy of your books, settings and activity log on this PC)?' + #13#10 +
       'Choose No to keep it for a later reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{commonappdata}\AiFyn\MIS'), True, True, True);
  end;
end;

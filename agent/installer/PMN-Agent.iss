#ifndef AgentVersion
  #define AgentVersion "1.3.3"
#endif

[Setup]
AppId={{49137844-8017-45CD-BFB5-95737995FC76}
AppName=PMN Manager Agent
AppVersion={#AgentVersion}
AppPublisher=PARMETON Network
AppPublisherURL=https://parmeton-network.com/
AppSupportURL=https://github.com/MaarekXL/PMN-Manager
DefaultDirName={localappdata}\Programs\PMN Manager Agent
DefaultGroupName=PMN Manager Agent
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
SetupIconFile={#BrandDir}\PMN.ico
UninstallDisplayIcon={app}\PMN-Agent.exe
WizardStyle=modern dark polar
WizardImageFile={#BrandDir}\PMN-sidebar.png
WizardSmallImageFile={#BrandDir}\PMN-mark.png
WizardImageBackColor=#060A18
WizardSmallImageBackColor=#060A18
DisableWelcomePage=no
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no
Compression=lzma2
SolidCompression=yes
OutputDir={#SetupOutput}
OutputBaseFilename=PMN-Manager-Agent-Setup-{#AgentVersion}-x64

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "autostart"; Description: "Start PMN Manager when I sign in to Windows"
Name: "administrator"; Description: "Run PMN Manager as administrator (Windows asks for approval)"; Flags: unchecked

[Files]
Source: "{#PayloadDir}\PMN-Agent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\PMN-Agent-Background.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\README-Windows.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\webui\*"; DestDir: "{app}\webui"; Flags: ignoreversion; Excludes: ".settings.html,.settings.tmp"
Source: "{#PayloadDir}\ui-host\*"; DestDir: "{app}\ui-host"; Flags: ignoreversion recursesubdirs; Excludes: "*.xml"
Source: "{#PayloadDir}\sensors\*"; DestDir: "{app}\sensors"; Flags: ignoreversion recursesubdirs
Source: "{#PayloadDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs

[InstallDelete]
Type: files; Name: "{group}\Démarrer l'agent PMN.lnk"
Type: files; Name: "{group}\Arrêter l'agent PMN.lnk"
Type: files; Name: "{group}\Modifier les paramètres de l'agent PMN.lnk"
Type: files; Name: "{group}\Guide de l'agent PMN.lnk"
Type: files; Name: "{group}\Start PMN Agent.lnk"
Type: files; Name: "{group}\Stop PMN Agent.lnk"
Type: files; Name: "{group}\Edit PMN Agent settings.lnk"

[Icons]
Name: "{group}\PMN Manager"; Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--settings"; IconFilename: "{app}\PMN-Agent.exe"
Name: "{group}\PMN Agent guide"; Filename: "{sys}\notepad.exe"; Parameters: """{app}\README-Windows.md"""; IconFilename: "{app}\PMN-Agent.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PMNManagerAgent"; ValueData: """{app}\PMN-Agent-Background.exe"" --tray"; Flags: uninsdeletevalue; Check: ShouldAutoStart

[Run]
Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--settings"; Description: "Open PMN Manager settings"; Flags: postinstall nowait skipifsilent
Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--tray"; Flags: nowait skipifnotsilent; Check: StartAfterSilentInstall

[UninstallDelete]
Type: files; Name: "{app}\agent.ini"
Type: files; Name: "{app}\provision.ini"
Type: files; Name: "{app}\run-as-administrator"
Type: files; Name: "{app}\settings.json"
Type: files; Name: "{app}\settings.tmp"
Type: files; Name: "{app}\leases.json"
Type: files; Name: "{app}\leases.tmp"
Type: files; Name: "{app}\agent.log"
Type: files; Name: "{app}\agent.log.1"
Type: files; Name: "{app}\webui\.settings.html"
Type: files; Name: "{app}\webui\.settings.tmp"
Type: filesandordirs; Name: "{app}\webview-profile"

[Code]
const
  StartupKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  StartupValue = 'PMNManagerAgent';
  AdministratorMarker = 'run-as-administrator';
  StopFailed = 'The installed PMN Manager did not stop in time. Stop it and try again.';

var
  Provision: TArrayOfString;
  ExistingApp, ExistingStartup, ExistingAdministrator, TasksInitialized: Boolean;

function OptionValue(Key: String; var Value: String): Boolean;
var
  J: Integer;
  Prefix, Arg: String;
begin
  Result := False;
  Value := '';
  Prefix := '/' + Key + '=';
  for J := 1 to ParamCount do
  begin
    Arg := ParamStr(J);
    if CompareText(Copy(Arg, 1, Length(Prefix)), Prefix) = 0 then
    begin
      Value := Trim(Copy(Arg, Length(Prefix) + 1, MaxInt));
      Result := True;
    end;
  end;
end;

procedure AddProvision(Line: String);
var
  Size: Integer;
begin
  Size := GetArrayLength(Provision);
  SetArrayLength(Provision, Size + 1);
  Provision[Size] := Line;
end;

function AddOption(Option, Setting: String): Boolean;
var
  Value: String;
begin
  Result := OptionValue(Option, Value);
  if Result then AddProvision(Setting + '=' + Value);
end;

procedure InitializeWizard;
var
  Ignored, PreviousPath: String;
begin
  ExistingApp := GetPreviousData('Installed', '') = 'yes';
  if not ExistingApp then
    ExistingApp := RegValueExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{49137844-8017-45CD-BFB5-95737995FC76}_is1', 'DisplayName');
  ExistingStartup := RegQueryStringValue(HKCU, StartupKey, StartupValue, Ignored) and (Ignored <> '');
  PreviousPath := GetPreviousData('InstallPath', '');
  ExistingAdministrator := (PreviousPath <> '') and FileExists(AddBackslash(PreviousPath) + AdministratorMarker);
end;

procedure CurPageChanged(PageID: Integer);
var
  Ignored, Selected: String;
begin
  if (PageID = wpSelectTasks) and not TasksInitialized then
  begin
    TasksInitialized := True;
    if ExistingApp and not OptionValue('TASKS', Ignored) and not OptionValue('MERGETASKS', Ignored) then
    begin
      Selected := '';
      if ExistingStartup then Selected := 'autostart';
      if ExistingAdministrator then
        if Selected = '' then Selected := 'administrator'
        else Selected := Selected + ',administrator';
      WizardSelectTasks(Selected);
    end;
  end;
end;

function ShouldRunAsAdministrator: Boolean;
var
  Ignored: String;
begin
  if WizardSilent and ExistingApp and not OptionValue('TASKS', Ignored) and not OptionValue('MERGETASKS', Ignored) then
    Result := ExistingAdministrator
  else
    Result := WizardIsTaskSelected('administrator');
end;

function ShouldAutoStart: Boolean;
var
  Ignored: String;
begin
  if WizardSilent and ExistingApp and not OptionValue('TASKS', Ignored) and not OptionValue('MERGETASKS', Ignored) then
    Result := ExistingStartup
  else
    Result := WizardIsTaskSelected('autostart');
end;

function StartAfterSilentInstall: Boolean;
begin
  Result := ShouldAutoStart and not ShouldRunAsAdministrator;
end;

function StopApp: Boolean;
var
  Exe: String;
  ExitCode: Integer;
begin
  Exe := ExpandConstant('{app}\PMN-Agent-Background.exe');
  Result := not FileExists(Exe);
  if not Result then
    Result := Exec(Exe, '--stop-installed', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
end;

function ValidAddress(Address: String): Boolean;
var
  LabelText: String;
  J, Separator, Labels: Integer;
  Numeric: Boolean;
begin
  Result := False;
  if Address = '' then
  begin
    Result := True;
    Exit;
  end;
  if Length(Address) > 253 then Exit;
  Numeric := True;
  for J := 1 to Length(Address) do
  begin
    if Pos(Address[J], 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-.') = 0 then Exit;
    if Pos(Address[J], '0123456789.') = 0 then Numeric := False;
  end;
  if (not Numeric) and (Address[Length(Address)] = '.') then Delete(Address, Length(Address), 1);
  Labels := 0;
  repeat
    Separator := Pos('.', Address);
    if Separator = 0 then Separator := Length(Address) + 1;
    LabelText := Copy(Address, 1, Separator - 1);
    if (LabelText = '') or (Length(LabelText) > 63) then Exit;
    if (LabelText[1] = '-') or (LabelText[Length(LabelText)] = '-') then Exit;
    if Numeric and ((Length(LabelText) > 3) or (StrToIntDef(LabelText, 256) > 255) or
       (IntToStr(StrToIntDef(LabelText, -1)) <> LabelText)) then Exit;
    Inc(Labels);
    if Separator > Length(Address) then Break;
    Delete(Address, 1, Separator);
  until False;
  Result := (not Numeric) or (Labels = 4);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Address, Id, Port, Second, SecondID: String;
  HasSecond, HasSecondID: Boolean;
begin
  Result := '';
  SetArrayLength(Provision, 0);
  AddProvision('[agent]');
  if OptionValue('DISPLAY', Address) then
  begin
    if not ValidAddress(Address) then
      Result := 'Enter a display IPv4 address or host name without a URL or port.';
    AddProvision('display=' + Address);
  end;
  AddOption('PCNAME', 'name');
  AddOption('GPU', 'gpu');
  if OptionValue('PCID', Id) then
  begin
    if (StrToIntDef(Id, -1) < 0) or (StrToIntDef(Id, -1) > 15) then
      Result := 'PC ID must be between 0 and 15.';
    AddProvision('id=' + Id);
  end;
  if OptionValue('UDPPORT', Port) then
  begin
    if (StrToIntDef(Port, -1) < 1) or (StrToIntDef(Port, -1) > 65535) then
      Result := 'UDP port must be between 1 and 65535.';
    AddProvision('port=' + Port);
  end;
  HasSecond := OptionValue('GPU2', Second);
  HasSecondID := OptionValue('GPUID2', SecondID);
  if HasSecond or HasSecondID then
  begin
    if HasSecond and (Second = '') then AddProvision('gpu_slot=')
    else if HasSecond and HasSecondID and (StrToIntDef(SecondID, -1) >= 0) and (StrToIntDef(SecondID, -1) <= 15) then
      AddProvision('gpu_slot=' + SecondID + '=' + Second)
    else
      Result := 'Provide a second GPU and a PC ID between 0 and 15.';
  end;
  if (Result = '') and not StopApp then Result := StopFailed;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Installed', 'yes');
  SetPreviousData(PreviousDataKey, 'InstallPath', ExpandConstant('{app}'));
end;

function MoveFileEx(ExistingFileName, NewFileName: String; Flags: LongWord): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

procedure CurStepChanged(Step: TSetupStep);
var
  Path, TempPath: String;
begin
  if Step <> ssPostInstall then Exit;
  Path := ExpandConstant('{app}\' + AdministratorMarker);
  if ShouldRunAsAdministrator then
  begin
    if not SaveStringToFile(Path, 'enabled', False) then
      RaiseException('Could not save the selected Windows administrator option.');
  end
  else if FileExists(Path) and not DeleteFile(Path) then
    RaiseException('Could not turn off the Windows administrator option.');
  if GetArrayLength(Provision) > 1 then
  begin
    Path := ExpandConstant('{app}\provision.ini');
    TempPath := Path + '.tmp';
    if not SaveStringsToUTF8FileWithoutBOM(TempPath, Provision, False) or not MoveFileEx(TempPath, Path, 9) then
    begin
      DeleteFile(TempPath);
      RaiseException('Could not save unattended PMN Manager settings.');
    end;
  end;
  if not ShouldAutoStart then RegDeleteValue(HKCU, StartupKey, StartupValue);
end;

function InitializeUninstall: Boolean;
begin
  Result := StopApp;
  if not Result then SuppressibleMsgBox(StopFailed, mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if Step = usPostUninstall then RegDeleteValue(HKCU, StartupKey, StartupValue);
end;

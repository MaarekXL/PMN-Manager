#ifndef AgentVersion
  #define AgentVersion "1.0.0"
#endif

[Setup]
AppId={{49137844-8017-45CD-BFB5-95737995FC76}
AppName=PMN Manager Agent
AppVersion={#AgentVersion}
AppPublisher=PMN
AppPublisherURL=https://github.com/MaarekXL/PMN-Manager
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
CloseApplications=yes
RestartApplications=no
Compression=lzma2
SolidCompression=yes
OutputDir={#SetupOutput}
OutputBaseFilename=PMN-Manager-Agent-Setup-{#AgentVersion}-x64

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[CustomMessages]
english.NetTitle=PMN-Manager display
french.NetTitle=Écran PMN-Manager
english.NetSub=Enter the address shown on the display in your local network.
french.NetSub=Saisissez l'adresse affichée par l'écran sur votre réseau local.
english.NetHint=Leave the address blank to install before connecting a display.
french.NetHint=Laissez l'adresse vide pour installer avant de connecter un écran.
english.Destination=Display IPv4 address or host name
french.Destination=Adresse IPv4 ou nom de l'écran
english.Port=UDP port
french.Port=Port UDP
english.Id=PC ID (0 to 15)
french.Id=ID du PC (0 à 15)
english.Computer=PC name (optional, defaults to the Windows name)
french.Computer=Nom du PC (facultatif, nom Windows par défaut)
english.GpuTitle=Graphics cards
french.GpuTitle=Cartes graphiques
english.GpuSub=Each GPU takes one slot in the display's PCs menu.
french.GpuSub=Chaque GPU occupe une fiche dans le menu PCs de l'écran.
english.GpuHint=Leave the primary GPU blank for automatic selection. Give a second GPU its own unused PC ID.
french.GpuHint=Laissez le GPU principal vide pour la sélection automatique. Donnez au deuxième GPU un ID de PC libre.
english.MainGpu=Primary GPU (e.g. RTX 4070 or A750)
french.MainGpu=GPU principal (p. ex. RTX 4070 ou A750)
english.SecondGpu=Second GPU (optional, e.g. UHD or RX 7600)
french.SecondGpu=Deuxième GPU (facultatif, p. ex. UHD ou RX 7600)
english.SecondId=Second GPU PC ID
french.SecondId=ID du PC pour le deuxième GPU
english.AutoStart=Start PMN Agent when I sign in to Windows
french.AutoStart=Lancer l'agent PMN à l'ouverture de ma session Windows
english.Launch=Start PMN Agent now
french.Launch=Démarrer l'agent PMN maintenant
english.Start=Start PMN Agent
french.Start=Démarrer l'agent PMN
english.Stop=Stop PMN Agent
french.Stop=Arrêter l'agent PMN
english.Config=Edit PMN Agent settings
french.Config=Modifier les paramètres de l'agent PMN
english.Guide=PMN Agent guide
french.Guide=Guide de l'agent PMN
english.BadAddress=Enter an IPv4 address or host name without a URL, port, or spaces.
french.BadAddress=Saisissez une adresse IPv4 ou un nom d'hôte sans URL, port ni espace.
english.BadNumber=Use a port from 1 to 65535 and a PC ID from 0 to 15.
french.BadNumber=Utilisez un port de 1 à 65535 et un ID de PC de 0 à 15.
english.BadGpu=Choose a different GPU and a different PC ID (0 to 15) for the second slot.
french.BadGpu=Choisissez un GPU différent et un autre ID de PC (0 à 15) pour la deuxième fiche.
english.StopFailed=The installed PMN Agent did not stop in time. Stop it and run this operation again.
french.StopFailed=L'agent PMN installé ne s'est pas arrêté à temps. Arrêtez-le et relancez l'opération.
english.ConfigFailed=Could not save the PMN Agent settings.
french.ConfigFailed=Impossible d'enregistrer les paramètres de l'agent PMN.

[Tasks]
Name: "autostart"; Description: "{cm:AutoStart}"

[Files]
Source: "{#PayloadDir}\PMN-Agent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\PMN-Agent-Background.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\README-Windows.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\sensors\*"; DestDir: "{app}\sensors"; Flags: ignoreversion recursesubdirs
Source: "{#PayloadDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{group}\{cm:Start}"; Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--installed"; IconFilename: "{app}\PMN-Agent.exe"
Name: "{group}\{cm:Stop}"; Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--stop-installed"; IconFilename: "{app}\PMN-Agent.exe"
Name: "{group}\{cm:Config}"; Filename: "{sys}\notepad.exe"; Parameters: """{app}\agent.ini"""
Name: "{group}\{cm:Guide}"; Filename: "{sys}\notepad.exe"; Parameters: """{app}\README-Windows.md"""

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PMNManagerAgent"; ValueData: """{app}\PMN-Agent-Background.exe"" --installed"; Flags: uninsdeletevalue; Check: ShouldAutoStart

[Run]
Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--installed"; Description: "{cm:Launch}"; Flags: postinstall nowait skipifsilent; Check: HasDisplay
Filename: "{app}\PMN-Agent-Background.exe"; Parameters: "--installed"; Flags: nowait skipifnotsilent; Check: ShouldAutoStart

[UninstallDelete]
Type: files; Name: "{app}\agent.ini"
Type: files; Name: "{app}\agent.log"
Type: files; Name: "{app}\agent.log.1"

[Code]
const
  StartupKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  StartupValue = 'PMNManagerAgent';

var
  NetworkPage, GpuPage: TInputQueryWizardPage;
  Existing: TStringList;
  LoadedDir: String;

function MoveFileEx(ExistingFileName, NewFileName: String; Flags: LongWord): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

function SavedValue(Key, Fallback: String): String;
var
  J: Integer;
  Prefix: String;
begin
  Result := Fallback;
  Prefix := Key + '=';
  for J := 0 to Existing.Count - 1 do
    if Pos(Prefix, Existing[J]) = 1 then
    begin
      Result := Trim(Copy(Existing[J], Length(Prefix) + 1, MaxInt));
      Exit;
    end;
end;

function SetupValue(Key, Fallback: String): String;
var
  J: Integer;
  Prefix, Arg: String;
begin
  Result := Fallback;
  Prefix := '/' + Key + '=';
  for J := 1 to ParamCount do
  begin
    Arg := ParamStr(J);
    if CompareText(Copy(Arg, 1, Length(Prefix)), Prefix) = 0 then
      Result := Trim(Copy(Arg, Length(Prefix) + 1, MaxInt));
  end;
end;

procedure LoadSettings;
var
  Folder, Slot: String;
  Lines: TArrayOfString;
  J, Separator: Integer;
begin
  Folder := WizardDirValue;
  if CompareText(Folder, LoadedDir) = 0 then Exit;
  LoadedDir := Folder;
  Existing.Clear;
  if LoadStringsFromFile(AddBackslash(Folder) + 'agent.ini', Lines) then
    for J := 0 to GetArrayLength(Lines) - 1 do Existing.Add(Lines[J]);

  NetworkPage.Values[0] := SetupValue('DISPLAY', SavedValue('display', ''));
  NetworkPage.Values[1] := SetupValue('UDPPORT', SavedValue('port', '42100'));
  NetworkPage.Values[2] := SetupValue('PCID', SavedValue('id', '0'));
  NetworkPage.Values[3] := SetupValue('PCNAME', SavedValue('name', ''));
  GpuPage.Values[0] := SetupValue('GPU', SavedValue('gpu', ''));
  Slot := SavedValue('gpu_slot', '');
  Separator := Pos('=', Slot);
  if Separator > 0 then
  begin
    GpuPage.Values[1] := Copy(Slot, Separator + 1, MaxInt);
    GpuPage.Values[2] := Copy(Slot, 1, Separator - 1);
  end
  else
  begin
    GpuPage.Values[1] := '';
    GpuPage.Values[2] := '';
  end;
  GpuPage.Values[1] := SetupValue('GPU2', GpuPage.Values[1]);
  GpuPage.Values[2] := SetupValue('GPUID2', GpuPage.Values[2]);
end;

procedure InitializeWizard;
begin
  Existing := TStringList.Create;
  NetworkPage := CreateInputQueryPage(wpSelectDir, CustomMessage('NetTitle'),
    CustomMessage('NetSub'), CustomMessage('NetHint'));
  NetworkPage.Add(CustomMessage('Destination'), False);
  NetworkPage.Add(CustomMessage('Port'), False);
  NetworkPage.Add(CustomMessage('Id'), False);
  NetworkPage.Add(CustomMessage('Computer'), False);
  NetworkPage.Edits[0].MaxLength := 253;
  NetworkPage.Edits[1].MaxLength := 5;
  NetworkPage.Edits[2].MaxLength := 2;
  NetworkPage.Edits[3].MaxLength := 48;
  GpuPage := CreateInputQueryPage(NetworkPage.ID, CustomMessage('GpuTitle'),
    CustomMessage('GpuSub'), CustomMessage('GpuHint'));
  GpuPage.Add(CustomMessage('MainGpu'), False);
  GpuPage.Add(CustomMessage('SecondGpu'), False);
  GpuPage.Add(CustomMessage('SecondId'), False);
  GpuPage.Edits[0].MaxLength := 128;
  GpuPage.Edits[1].MaxLength := 128;
  GpuPage.Edits[2].MaxLength := 2;
end;

procedure CurPageChanged(PageID: Integer);
begin
  if PageID = NetworkPage.ID then LoadSettings;
end;

function HasDisplay: Boolean;
begin
  Result := Trim(NetworkPage.Values[0]) <> '';
end;

function ShouldAutoStart: Boolean;
begin
  Result := HasDisplay and WizardIsTaskSelected('autostart');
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
    if Numeric and ((Length(LabelText) > 3) or (StrToIntDef(LabelText, 256) > 255)) then Exit;
    Inc(Labels);
    if Separator > Length(Address) then Break;
    Delete(Address, 1, Separator);
  until False;
  Result := (not Numeric) or (Labels = 4);
end;

function ValidateNetwork: String;
var
  Port, ID: Integer;
begin
  Result := '';
  if not ValidAddress(Trim(NetworkPage.Values[0])) then
  begin
    Result := CustomMessage('BadAddress');
    Exit;
  end;
  Port := StrToIntDef(Trim(NetworkPage.Values[1]), -1);
  ID := StrToIntDef(Trim(NetworkPage.Values[2]), -1);
  if (Port < 1) or (Port > 65535) or (ID < 0) or (ID > 15) then
    Result := CustomMessage('BadNumber');
end;

function ValidateGpu: String;
var
  Slot: Integer;
begin
  Result := '';
  if Trim(GpuPage.Values[1]) = '' then Exit;
  Slot := StrToIntDef(Trim(GpuPage.Values[2]), -1);
  if (Slot < 0) or (Slot > 15) or (Slot = StrToIntDef(Trim(NetworkPage.Values[2]), -1))
    or (CompareText(Trim(GpuPage.Values[0]), Trim(GpuPage.Values[1])) = 0) then
    Result := CustomMessage('BadGpu');
end;

function NextButtonClick(PageID: Integer): Boolean;
var
  Problem: String;
begin
  Problem := '';
  if PageID = NetworkPage.ID then Problem := ValidateNetwork;
  if PageID = GpuPage.ID then Problem := ValidateGpu;
  Result := Problem = '';
  if not Result then MsgBox(Problem, mbError, MB_OK);
end;

function StopApp: Boolean;
var
  Exe: String;
  ExitCode: Integer;
begin
  Exe := ExpandConstant('{app}\PMN-Agent-Background.exe');
  if not FileExists(Exe) then
  begin
    Result := True;
    Exit;
  end;
  Result := Exec(Exe, '--stop-installed', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  LoadSettings;
  Result := ValidateNetwork;
  if Result = '' then Result := ValidateGpu;
  if (Result = '') and not StopApp then Result := CustomMessage('StopFailed');
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Lines: TArrayOfString;
  Path, TempPath: String;
begin
  if Step <> ssPostInstall then Exit;
  SetArrayLength(Lines, 11);
  Lines[0] := '[agent]';
  Lines[1] := 'display=' + Trim(NetworkPage.Values[0]);
  Lines[2] := 'port=' + IntToStr(StrToInt(Trim(NetworkPage.Values[1])));
  Lines[3] := 'id=' + IntToStr(StrToInt(Trim(NetworkPage.Values[2])));
  Lines[4] := 'gpu=' + Trim(GpuPage.Values[0]);
  Lines[5] := 'gpu_slot=';
  if Trim(GpuPage.Values[1]) <> '' then
    Lines[5] := Lines[5] + IntToStr(StrToInt(Trim(GpuPage.Values[2]))) + '=' + Trim(GpuPage.Values[1]);
  Lines[6] := 'sensors=' + SavedValue('sensors', 'true');
  Lines[7] := 'storage=' + SavedValue('storage', 'all');
  Lines[8] := 'interface=' + SavedValue('interface', '');
  Lines[9] := 'interval=' + SavedValue('interval', '1');
  Lines[10] := 'name=' + Trim(NetworkPage.Values[3]);
  Path := ExpandConstant('{app}\agent.ini');
  TempPath := Path + '.tmp';
  if not SaveStringsToUTF8FileWithoutBOM(TempPath, Lines, False) or not MoveFileEx(TempPath, Path, 9) then
  begin
    DeleteFile(TempPath);
    RaiseException(CustomMessage('ConfigFailed'));
  end;
  if not ShouldAutoStart then RegDeleteValue(HKCU, StartupKey, StartupValue);
end;

function InitializeUninstall: Boolean;
begin
  Result := StopApp;
  if not Result then SuppressibleMsgBox(CustomMessage('StopFailed'), mbError, MB_OK, IDOK);
end;

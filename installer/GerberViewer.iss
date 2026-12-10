; Inno Setup script for Gerber PCB Viewer.
; Build the app first (pyinstaller gerber_viewer.spec), then compile this,
; or just run build_installer.bat from the project root.
;
; Run on a PC where the viewer is already installed, setup offers:
;   Repair / Update  - reinstall the program files in place (same folder and options)
;   Modify           - change the optional parts (desktop icon, Explorer "Open with")
;   Re-install       - remove the current installation, then install fresh
;   Uninstall        - remove the viewer

#define AppName      "Gerber PCB Viewer"
#define AppExe       "GerberViewer.exe"
#define AppPublisher "kullu1991"
#define AppURL       "https://github.com/kullu1991/exploded_gerber_viewer"
#define AppGuid      "6F3B2C1E-8A4D-4E7B-9C2F-1D5A7B3E9F40"
; The version is read from the built exe, so main.py's APP_VERSION is the only source
#define AppVersion   GetStringFileInfo("..\dist\GerberViewer\" + AppExe, "ProductVersion")

[Setup]
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; The folder page is shown or skipped by the code below (fresh install and
; Re-install show it; Repair / Modify keep the existing folder).
DisableDirPage=no
LicenseFile=..\LICENSE
; Installs for the current user without admin rights; the first page lets
; the user choose "all users" instead (asks for admin then). Over an existing
; installation the same mode is used again.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
UsePreviousPrivileges=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=GerberPCBViewer-{#AppVersion}-setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "openwith"; Description: "Add to Explorer's ""Open with"" menu for .zip, .rar and .7z archives"; GroupDescription: "Windows integration:"

[InstallDelete]
; Repair / update: start from a clean program folder, so files left over from
; an older build can't be picked up.
Type: filesandordirs; Name: "{app}\_internal"
; Modify: options switched off are removed
Type: files; Name: "{autodesktop}\{#AppName}.lnk"; Tasks: not desktopicon

[Files]
Source: "..\dist\GerberViewer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "GerberPCBViewer.App"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "GerberPCBViewer.App"; Tasks: desktopicon

[Registry]
; Offer the viewer in Explorer's "Open with" menu for Gerber archives
; (does not take over .zip / .rar / .7z as the default program).
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppName}"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".zip"; ValueData: ""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".rar"; ValueData: ""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".7z"; ValueData: ""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.zip\OpenWithList\{#AppExe}"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.rar\OpenWithList\{#AppExe}"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.7z\OpenWithList\{#AppExe}"; Flags: uninsdeletekey; Tasks: openwith
; Modify with "Open with" switched off: take the entries away again
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}"; Flags: deletekey; Tasks: not openwith
Root: HKA; Subkey: "Software\Classes\.zip\OpenWithList\{#AppExe}"; Flags: deletekey; Tasks: not openwith
Root: HKA; Subkey: "Software\Classes\.rar\OpenWithList\{#AppExe}"; Flags: deletekey; Tasks: not openwith
Root: HKA; Subkey: "Software\Classes\.7z\OpenWithList\{#AppExe}"; Flags: deletekey; Tasks: not openwith

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppGuid}}_is1';
  MODE_FRESH     = -1;
  MODE_REPAIR    = 0;
  MODE_MODIFY    = 1;
  MODE_REINSTALL = 2;
  MODE_UNINSTALL = 3;

var
  MaintPage: TInputOptionWizardPage;
  Installed: Boolean;
  InstalledVersion, InstalledDir, UninstallExe: String;
  Mode: Integer;
  ForceClose: Boolean;

function InitializeSetup(): Boolean;
var
  S: String;
begin
  Result := True;
  Mode := MODE_FRESH;
  // HKA = the hive of this install mode (UsePreviousPrivileges picks the
  // mode of an existing installation)
  Installed := RegQueryStringValue(HKA, UninstKey, 'UninstallString', S);
  if Installed then
  begin
    UninstallExe := RemoveQuotes(S);
    if not FileExists(UninstallExe) then
      UninstallExe := '';
    if not RegQueryStringValue(HKA, UninstKey, 'DisplayVersion', InstalledVersion) then
      InstalledVersion := '';
    if not RegQueryStringValue(HKA, UninstKey, 'InstallLocation', InstalledDir) then
      InstalledDir := '';
    InstalledDir := RemoveBackslashUnlessRoot(InstalledDir);
  end;
end;

procedure InitializeWizard();
var
  Same: Boolean;
  Desc: String;
begin
  if not Installed then
    exit;
  Same := (InstalledVersion = '{#AppVersion}');
  if InstalledVersion <> '' then
    Desc := '{#AppName} ' + InstalledVersion + ' is installed'
  else
    Desc := '{#AppName} is installed';
  if InstalledDir <> '' then
    Desc := Desc + ' in' + #13#10 + InstalledDir;
  Desc := Desc + '.' + #13#10 + #13#10 + 'What would you like to do?';

  MaintPage := CreateInputOptionPage(wpWelcome,
    'Existing installation found',
    'This setup contains {#AppName} {#AppVersion}.',
    Desc, True, False);
  if Same then
    MaintPage.Add('Repair' + #13#10 +
      'Copy the program files again, keeping the folder and your options. ' +
      'Fixes a damaged or incomplete installation.')
  else
    MaintPage.Add('Update to {#AppVersion}' + #13#10 +
      'Replace the installed version in the same folder, keeping your options.');
  MaintPage.Add('Modify' + #13#10 +
    'Change the optional parts: desktop shortcut and the Explorer "Open with" entry.');
  MaintPage.Add('Re-install' + #13#10 +
    'Remove the current installation completely, then install fresh ' +
    '(choose the folder and options again).');
  MaintPage.Add('Uninstall' + #13#10 +
    'Remove {#AppName} from this computer.');
  MaintPage.SelectedValueIndex := MODE_REPAIR;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if not Installed then
    exit;
  // the licence was accepted when it was first installed
  if PageID = wpLicense then
    Result := True
  else if (Mode = MODE_REPAIR) and ((PageID = wpSelectDir) or (PageID = wpSelectTasks)) then
    Result := True
  else if (Mode = MODE_MODIFY) and (PageID = wpSelectDir) then
    Result := True;
end;

// Wait (up to ~60 s) for the old uninstaller to finish removing itself.
procedure WaitForUninstaller();
var
  I: Integer;
begin
  for I := 1 to 240 do
  begin
    if not FileExists(UninstallExe) then
      exit;
    Sleep(250);
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Code: Integer;
begin
  Result := True;
  if not Installed or (MaintPage = nil) or (CurPageID <> MaintPage.ID) then
    exit;
  Mode := MaintPage.SelectedValueIndex;
  if ((Mode = MODE_REINSTALL) or (Mode = MODE_UNINSTALL)) and (UninstallExe = '') then
  begin
    MsgBox('The uninstaller of the current installation is missing, so it can''t be ' +
      'removed from here. Choose Repair to restore it first.', mbError, MB_OK);
    Result := False;
    exit;
  end;
  if Mode = MODE_UNINSTALL then
  begin
    // the uninstaller asks for confirmation itself
    if not Exec(UninstallExe, '', '', SW_SHOW, ewWaitUntilTerminated, Code) then
    begin
      MsgBox('Could not start the uninstaller: ' + SysErrorMessage(Code), mbError, MB_OK);
      Result := False;
      exit;
    end;
    WaitForUninstaller();
    if FileExists(UninstallExe) then
    begin
      Result := False;          // cancelled: stay on this page
      exit;
    end;
    ForceClose := True;
    WizardForm.Close;
    Result := False;
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if ForceClose then
    Confirm := False;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpReady) and Installed then
    case Mode of
      MODE_REPAIR:
        if InstalledVersion = '{#AppVersion}' then
          WizardForm.NextButton.Caption := 'Repair'
        else
          WizardForm.NextButton.Caption := 'Update';
      MODE_MODIFY:    WizardForm.NextButton.Caption := 'Modify';
      MODE_REINSTALL: WizardForm.NextButton.Caption := 'Re-install';
    end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if Installed and (Mode = MODE_REINSTALL) and (UninstallExe <> '') then
  begin
    WizardForm.PreparingLabel.Caption := 'Removing the current installation...';
    if not Exec(UninstallExe, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '',
                SW_HIDE, ewWaitUntilTerminated, Code) then
    begin
      Result := 'Could not remove the current installation: ' + SysErrorMessage(Code);
      exit;
    end;
    WaitForUninstaller();
    if FileExists(UninstallExe) then
      Result := 'The current installation could not be removed. Close {#AppName} and try again.';
  end;
end;

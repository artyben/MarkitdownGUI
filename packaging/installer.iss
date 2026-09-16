; MarkItDown GUI - Inno Setup installer script
; Specification §7.2 - per-user installation, no administrator rights required.
;
; Deliberately minimal system footprint, to keep the security review surface small:
;   * installs into the user's own profile (%LOCALAPPDATA%)
;   * no service, driver, scheduled task or shell extension
;   * no file associations
;   * no PATH modification
;   * registry writes confined to HKCU
;
; Built by tools/build_release.py, which supplies AppVersion from the package's own
; __version__ so that the installer cannot be labelled with a version the product
; does not carry. Building by hand without /DAppVersion is refused rather than
; defaulted, for the same reason.
;
; Build:  ISCC.exe installer.iss  /DAppVersion=<version>  /DSourceDir=<PyInstaller output>

#ifndef AppVersion
  #error "AppVersion must be supplied: run tools/build_release.py, or pass /DAppVersion=<version>"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\MarkItDownGUI"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

#define AppName        "MarkItDown GUI"
#define AppPublisher   "MarkItDown GUI Project"
#define AppExeName     "MarkItDownGUI.exe"
#define AppId          "{{8C4E1F27-6B3A-4D59-9E10-2A7F5B0C41D8}"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

; --- No administrator rights (Requirement A4) ---------------------------------
; PrivilegesRequired=lowest installs entirely within the user's profile. The installer never
; prompts for elevation and cannot write outside HKCU or %LOCALAPPDATA%.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

DefaultDirName={localappdata}\Programs\MarkItDownGUI
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
AllowNoIcons=yes

OutputDir={#OutputDir}
OutputBaseFilename=MarkItDownGUI-{#AppVersion}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; Uninstall entry is written under HKCU only.
UninstallDisplayName={#AppName} {#AppVersion}
UninstallDisplayIcon={app}\{#AppExeName}

; Shown before installation so the reviewer/user sees what the product does.
InfoBeforeFile=installer_info.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The application directory only. Settings under %APPDATA% are removed separately, with consent
; (see CurUninstallStepChanged below), because a user may be reinstalling.
Type: filesandordirs; Name: "{app}"

[Code]
{ Settings removal is offered during an interactive uninstall. A SILENT uninstall retains them,
  which is deliberate: silent uninstalls are typically part of an upgrade, and a user should not
  lose their preferences to it. The settings file holds only preferences and the chosen output
  folder - no document content and no file history (specification §6.4). }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  SettingsDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    SettingsDir := ExpandConstant('{userappdata}\MarkItDownGUI');
    if DirExists(SettingsDir) then
    begin
      if MsgBox('Also remove your MarkItDown GUI settings?' + #13#10 +
                'These contain only your preferences and chosen output folder - ' +
                'no documents or file history.',
                mbConfirmation, MB_YESNO) = IDYES then
        DelTree(SettingsDir, True, True, True);
    end;
  end;
end;

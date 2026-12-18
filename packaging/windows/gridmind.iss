; GRIDMIND Desktop v4.0.0 — Inno Setup 6 installer definition.
; Compiles dist\GRIDMIND\ into GRIDMIND_Setup.exe with Desktop + Start Menu
; shortcuts, a registered uninstaller and bundled LICENSE.

#define MyAppName "GRIDMIND"
#define MyAppVersion "4.0.0"
#define MyAppPublisher "Ponvasanth"
#define MyAppURL "https://github.com/PonvasanthPon/GridMind"
#define MyAppExeName "GRIDMIND.exe"
#define MyAppDescription "Native Qt 6 Edge AI Digital Twin Engineering Workstation (Software-Only)"

[Setup]
AppId={{8E4A7E42-9E0F-4D6F-A7A1-6D5C4C0E4A10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
AppComments={#MyAppDescription}
VersionInfoVersion={#MyAppVersion}.0.0
DefaultDirName={autopf}\GRIDMIND
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
OutputDir=..\..\dist\installer
OutputBaseFilename=GRIDMIND_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
UninstallDisplayName={#MyAppName} {#MyAppVersion}
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: checkedonce

[Files]
Source: "..\..\dist\GRIDMIND\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\GRIDMIND Engineering Handbook"; Filename: "{app}\docs\handbook"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName} Desktop"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data\runtime"

; Inno Setup script for LP Ghana AI Studio
; Build the application first with LP_Ghana_AI_Studio.spec, then compile this
; script with Inno Setup 6 or newer.

#define MyAppName "LP Ghana AI Studio"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "LP Ghana AI"
#define MyAppExeName "LP Ghana AI Studio.exe"
#define MyAppId "{{7A9C4E42-3D6B-4F18-9A2E-6B1D5C0E8F31}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\LP Ghana AI Studio
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
OutputDir=installer_output
OutputBaseFilename=LP_Ghana_AI_Studio_Setup
SetupLogging=yes
Compression=lzma2/fast
SolidCompression=yes
LZMA2Dictionary=64MB
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
LicenseFile=

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "launchapp"; Description: "Launch LP Ghana AI Studio now"; GroupDescription: "After installation:"

[Files]
Source: "dist\LP_Ghana_AI_Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autoprograms}\{#MyAppName}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent; Tasks: launchapp

; Inno Setup script for LoreLock Studio (per-user install, preserves %LOCALAPPDATA%\LoreLock data on upgrades)
#define MyAppName "LoreLock Studio"
#ifndef MyAppVersion
  #define MyAppVersion "1.6.0"
#endif
#define MyAppPublisher "LoreLock Studio"
#define MyAppURL "https://github.com/hairo786/lorelock"
#define MyAppExeName "LoreLockStudio.exe"

[Setup]
AppId={{8D7A4E2E-6F44-4B3F-9E2E-9C1B7B3F4A50}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\LoreLock\App
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=LoreLockStudio-v{#MyAppVersion}-Setup
SetupIconFile=..\web\icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\LoreLockStudio\*"; DestDir: "{app}"; Excludes: "Install-LoreLock.*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
Name: "{localappdata}\LoreLock\raw\_inbox"
Name: "{localappdata}\LoreLock\work"
Name: "{localappdata}\LoreLock\library"

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

#define MyAppName "ПТО-АССИСТЕНТ"
#define MyAppVersion "0.8.0"
#define MyAppExeName "ПТО-АССИСТЕНТ.exe"

[Setup]
AppId={{8F9F39B6-2F0C-4D7B-8B51-7C8F6D2C0A21}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\ПТО-АССИСТЕНТ
DefaultGroupName={#MyAppName}
OutputDir=Output
OutputBaseFilename=ПТО-АССИСТЕНТ_Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
SetupIconFile=app\assets\app_icon.ico
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\ПТО-АССИСТЕНТ\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительные задачи:"; Flags: unchecked

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить ПТО-АССИСТЕНТ"; Flags: nowait postinstall skipifsilent

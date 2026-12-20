; Inno Setup script - makes a normal "Next > Next > Install" Setup wizard
[Setup]
AppName=Any Video Download
AppVersion=1.0
AppPublisher=Any Video Download
DefaultDirName={autopf}\Any Video Download
DefaultGroupName=Any Video Download
OutputBaseFilename=AnyVideoDownload_Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=Any Video Download

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked
Name: "startup"; Description: "Start with Windows"; Flags: unchecked

[Files]
Source: "dist\AnyVideoDownload.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Any Video Download"; Filename: "{app}\AnyVideoDownload.exe"
Name: "{group}\Uninstall"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Any Video Download"; Filename: "{app}\AnyVideoDownload.exe"; Tasks: desktopicon
Name: "{userstartup}\Any Video Download"; Filename: "{app}\AnyVideoDownload.exe"; Tasks: startup

[Run]
Filename: "{app}\AnyVideoDownload.exe"; Description: "Launch Any Video Download"; Flags: nowait postinstall skipifsilent

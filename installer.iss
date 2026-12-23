[Setup]
AppName=SamDownloader
AppVersion=1.2.7
AppPublisher=SA Brothers
AppCopyright=Developed by SA Brothers
DefaultDirName={autopf}\SamDownloader
DefaultGroupName=SamDownloader
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=release
OutputBaseFilename=SamDownloader-Setup-Windows
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\SamDownloader.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "dist\SamDownloader\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\SamDownloader"; Filename: "{app}\SamDownloader.exe"
Name: "{group}\Uninstall SamDownloader"; Filename: "{uninstallexe}"
Name: "{autodesktop}\SamDownloader"; Filename: "{app}\SamDownloader.exe"; Tasks: desktopicon

[Registry]
; "Start SamDownloader when this computer starts" (set by the app): removed on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "SamDownloader"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\SamDownloader.exe"; Description: "Launch SamDownloader"; Flags: nowait postinstall skipifsilent
; In-app updates run this installer with /SILENT: reopen the app afterwards.
Filename: "{app}\SamDownloader.exe"; Flags: nowait skipifnotsilent

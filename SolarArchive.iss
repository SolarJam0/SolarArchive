; Build using build_release.py; BUNDLE and RELEASE are supplied by ISCC /D.
#ifndef BUNDLE
  #error BUNDLE is required. Run Build Windows.bat.
#endif
#ifndef RELEASE
  #error RELEASE is required. Run Build Windows.bat.
#endif
[Setup]
AppId={{B0D81BCC-9979-4551-B3D2-5B235AF239A1}
AppName=SolarArchive
AppVersion=1.0.0-rc2
AppPublisher=SolarArchive
DefaultDirName={localappdata}\Programs\SolarArchive
DisableProgramGroupPage=yes
DefaultGroupName=SolarArchive
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#RELEASE}
OutputBaseFilename=SolarArchive-Setup-1.0.0-rc2-x64
SetupIconFile=assets\solararchive.ico
UninstallDisplayIcon={app}\SolarArchive.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
DisableDirPage=yes
[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
Name: association; Description: "Register SolarArchive as an Open with option for .solarworld files"
[Files]
Source: "{#BUNDLE}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installed.mode"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\SolarArchive"; Filename: "{app}\SolarArchive.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\SolarArchive"; Filename: "{app}\SolarArchive.exe"; WorkingDir: "{app}"; Tasks: desktopicon
[Registry]
Root: HKCU; Subkey: "Software\Classes\.solarworld\OpenWithProgids"; ValueType: string; ValueName: "SolarArchive.World"; ValueData: ""; Flags: uninsdeletevalue; Tasks: association
Root: HKCU; Subkey: "Software\Classes\SolarArchive.World"; ValueType: string; ValueName: ""; ValueData: "SolarArchive universe"; Flags: uninsdeletekey; Tasks: association
Root: HKCU; Subkey: "Software\Classes\SolarArchive.World\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\SolarArchive.exe,0"; Tasks: association
Root: HKCU; Subkey: "Software\Classes\SolarArchive.World\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\SolarArchive.exe"" ""%1"""; Tasks: association
[Run]
Filename: "{app}\SolarArchive.exe"; Description: "Launch SolarArchive"; Flags: nowait postinstall skipifsilent

; SPDX-License-Identifier: GPL-3.0-only
#ifndef BUNDLE
  #error BUNDLE is required
#endif
#ifndef RELEASE
  #error RELEASE is required
#endif
[Setup]
; Deliberately distinct from the existing compiled RC3 installer.
AppId={{6CBB1D32-EB26-45FC-8A44-7080E6E42CF7}
AppName=SolarArchive (Online Setup)
AppVersion=1.0.0-rc3-online.1
AppPublisher=SolarArchive
DefaultDirName={localappdata}\Programs\SolarArchiveOnline
DisableDirPage=yes
DisableProgramGroupPage=yes
DefaultGroupName=SolarArchive Online
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#RELEASE}
OutputBaseFilename=SolarArchive-Online-Setup-1.0.0-rc3-x64
SetupIconFile={#BUNDLE}\assets\solararchive.ico
LicenseFile={#BUNDLE}\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
[Files]
Source: "{#BUNDLE}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{autoprograms}\SolarArchive Online"; Filename: "{app}\Launch SolarArchive.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\assets\solararchive.ico"
Name: "{autodesktop}\SolarArchive Online"; Filename: "{app}\Launch SolarArchive.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\assets\solararchive.ico"; Tasks: desktopicon
[Run]
Filename: "{cmd}"; Parameters: "/c ""{app}\Launch SolarArchive.cmd"""; Description: "Launch SolarArchive (internet required on first run)"; Flags: postinstall nowait skipifsilent
; No UninstallDelete: runtime and user-created archive data are not removed automatically.

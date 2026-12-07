#ifndef AgentBundle
  #error AgentBundle must point to the PyInstaller bundle.
#endif
#ifndef AgentVersion
  #error AgentVersion must be set.
#endif
#ifndef InstallerOutput
  #error InstallerOutput must be set.
#endif
#if Ver != EncodeVer(6, 7, 3)
  #error Use Inno Setup 6.7.3 to match the bundled compiler notices.
#endif

[Setup]
AppId={{81374DF7-4CAF-438D-A549-40370C6FF130}
AppName=VirtualDevice Agent
AppVersion={#AgentVersion}
DefaultDirName={localappdata}\Programs\VirtualDevice Agent
DefaultGroupName=VirtualDevice Agent
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\VirtualDevice-Agent.exe
CloseApplications=yes
CloseApplicationsFilter=VirtualDevice-Agent.exe
RestartApplications=no
OutputDir={#InstallerOutput}
OutputBaseFilename=VirtualDevice-Agent-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
LicenseFile={#AgentBundle}\licenses\Microsoft-Distributable-Code.txt

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Files]
Source: "{#AgentBundle}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\VirtualDevice Agent"; Filename: "{app}\VirtualDevice-Agent.exe"; WorkingDir: "{app}"
Name: "{userprograms}\VirtualDevice Agent - Üçüncü taraf lisansları"; Filename: "{app}\THIRD-PARTY-NOTICES.txt"

[Registry]
Root: HKCU; Subkey: "Software\Classes\virtualdevice-agent"; ValueType: string; ValueData: "URL:VirtualDevice Agent"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\virtualdevice-agent"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\virtualdevice-agent\shell\open\command"; ValueType: string; ValueData: """{app}\VirtualDevice-Agent.exe"" ""%1"""

[Run]
Filename: "{app}\VirtualDevice-Agent.exe"; Description: "VirtualDevice Agent'ı aç"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent

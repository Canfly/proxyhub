; Inno Setup: установщик ProxyHub для Windows (собирается в CI: iscc packaging\windows\proxyhub.iss)
#ifndef MyAppVersion
  #define MyAppVersion "0.3.2"
#endif
[Setup]
AppId={{B7C0B7B2-5A61-4C55-9D7F-4D2B4C7B9C11}
AppName=ProxyHub
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\ProxyHub
DefaultGroupName=ProxyHub
PrivilegesRequired=lowest
OutputBaseFilename=ProxyHub-Setup-{#MyAppVersion}-windows-x64
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\ProxyHub\proxyhub.exe

[Files]
Source: "..\..\dist\ProxyHub\*"; DestDir: "{app}\ProxyHub"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Ярлык на рабочем столе"; Flags: unchecked

[Icons]
Name: "{group}\ProxyHub"; Filename: "{app}\ProxyHub\proxyhub.exe"; Parameters: "run --stop-on-close"; IconFilename: "{app}\ProxyHub\proxyhub.exe"
Name: "{userdesktop}\ProxyHub"; Filename: "{app}\ProxyHub\proxyhub.exe"; Parameters: "run --stop-on-close"; Tasks: desktopicon

[Run]
Filename: "{app}\ProxyHub\proxyhub.exe"; Parameters: "install-cores"; Description: "Скачать ядра Xray и sing-box"; Flags: postinstall skipifsilent

[UninstallRun]
Filename: "{app}\ProxyHub\proxyhub.exe"; Parameters: "uninstall --purge"; Flags: runhidden waituntilterminated

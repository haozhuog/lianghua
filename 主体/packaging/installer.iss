; 量化面板 Windows 安装包（Inno Setup 6）
; 由 packaging/build.py --installer 调用：
;   ISCC.exe /DMyAppVersion=1.0.0 /DMyAppVersion4=1.0.0.0 packaging\installer.iss
;
; 安装到当前用户目录（默认 %LOCALAPPDATA%\量化面板），不需要管理员权限；
; 程序运行时数据就写在 exe 旁边的 data/、config/、归档/，因此不能装到 Program Files。
; 升级时不覆盖已有 data/（onlyifdoesntexist），卸载时保留 data/ 与 config/。

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#ifndef MyAppVersion4
  #define MyAppVersion4 "1.0.0.0"
#endif
#ifndef MyLangFile
  ; 有中文语言文件时由 build.py 传入；否则退回 Inno Setup 自带英文
  #define MyLangFile "compiler:Default.isl"
#endif
#define MyAppName "量化面板"
#define MyAppExeName "量化面板.exe"
#define MyAppPublisher "量化面板"

[Setup]
AppId={{7E1B7E5A-4D0B-4A5E-9A4B-2D6C8F3F6A11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename={#MyAppName}-v{#MyAppVersion}-win64-setup
SetupIconFile=量化面板.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion4}

[Languages]
Name: "default"; MessagesFile: "{#MyLangFile}"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："; Flags: unchecked

[Files]
; 程序文件（_internal、exe、README、config 模板等），data 单独处理
Source: "..\dist\量化面板\*"; DestDir: "{app}"; Excludes: "data\*"; Flags: ignoreversion recursesubdirs createallsubdirs
; 首次安装写入数据快照；升级不覆盖用户已经更新的 CSV；卸载保留用户数据
Source: "..\dist\量化面板\data\*"; DestDir: "{app}\data"; Flags: onlyifdoesntexist recursesubdirs createallsubdirs uninsneveruninstall

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; 删除程序注册的 Windows 计划任务；任务不存在时也按成功处理
Filename: "{sys}\cmd.exe"; Parameters: "/c schtasks /Delete /F /TN QuantPanel-Daily >nul 2>&1"; Flags: runhidden; RunOnceId: "RemoveDailyTask"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

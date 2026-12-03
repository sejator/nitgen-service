; Inno Setup script — Nitgen Service Gateway
; Build: iscc installer\nitgen-service-gateway.iss

#define AppName "Nitgen Service Gateway"
#define AppVersion "1.2.0"
#define AppPublisher "Nitgen"
#define AppExeName "NitgenServiceGateway.exe"

[Setup]
AppId={{8D3B4F0E-6A4E-4E4C-A2A5-6E9A3C2B8C2F}}
ChangesEnvironment=yes
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\dist
OutputBaseFilename=NitgenServiceGateway-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Auto-update ramah: kita hentikan proses lama sendiri lewat [Code].
; Matikan deteksi/prompt bawaan Inno agar tidak muncul dialog
; "Select action - Setup was unable to automatically close all applications".
CloseApplications=no
RestartApplications=no
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
SetupIconFile=..\assets\icon.ico
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Buat ikon di Desktop"; GroupDescription: "Shortcut:"
Name: "startupicon"; Description: "Jalankan otomatis saat Windows login"; GroupDescription: "Autostart:"

[Dirs]
Name: "{commonappdata}\NitgenServiceGateway"; Permissions: users-modify

[Files]
Source: "..\dist\NitgenServiceGateway.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\runtime\python313\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Parameters: "--show"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Parameters: "--show"; Tasks: desktopicon

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\python;{app}\python\Scripts"; Check: NeedsAddPath(ExpandConstant('{app}\python'))
Root: HKLM; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExeName}"" --hidden"; Flags: uninsdeletevalue; Tasks: startupicon

[Run]
Filename: "{app}\{#AppExeName}"; Parameters: "--hidden"; Description: "Jalankan {#AppName} sekarang"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /F /IM {#AppExeName}"; Flags: runhidden; RunOnceId: "stopapp"

[UninstallDelete]
Type: filesandordirs; Name: "{commonappdata}\NitgenServiceGateway"

[Code]
var
  AppWasRunning: Boolean;

function IsAppRunning(): Boolean;
var
  ResultCode: Integer;
begin
  // tasklist mengembalikan 0 bila proses ditemukan, 1 bila tidak
  Result := Exec('cmd.exe', '/c tasklist /FI "IMAGENAME eq {#AppExeName}" | find /I "{#AppExeName}" >NUL',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

procedure KillApp();
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /T /IM {#AppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // beri waktu OS melepas handle file
  Sleep(1500);
end;

function InitializeSetup(): Boolean;
begin
  AppWasRunning := IsAppRunning();
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Hentikan instance lama SEBELUM file ditimpa, agar tidak muncul
  // dialog "Setup was unable to automatically close all applications".
  if IsAppRunning() then begin
    Log('NitgenServiceGateway terdeteksi berjalan. Menghentikan paksa...');
    KillApp();
  end;
  if IsAppRunning() then begin
    // masih hidup? coba sekali lagi setelah jeda singkat
    Sleep(1500);
    KillApp();
  end;
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if (CurStep = ssPostInstall) and AppWasRunning then begin
    Log('Aplikasi sebelumnya berjalan; menjalankan ulang versi baru (--hidden).');
    Exec(ExpandConstant('{app}\{#AppExeName}'), '--hidden', ExpandConstant('{app}'),
      SW_HIDE, ewNoWait, ResultCode);
  end;
end;

function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', 'Path', OrigPath) then begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;

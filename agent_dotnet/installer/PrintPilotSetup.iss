; PrintPilot Windows Print Agent — Inno Setup Installer Script
; Prerequisites before compiling with Inno Setup (https://jrsoftware.org/isinfo.php):
;   1. Run agent_dotnet\build_windows_exe.bat to generate dist\win-x64\PrintPilotAgent.exe
;   2. Download portable SumatraPDF.exe (64-bit) into dist\win-x64\SumatraPDF.exe
;   3. Open this .iss file in Inno Setup Compiler and click Build -> Compile.

#define MyAppName "PrintPilot Agent"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "PrintPilot"
#define MyAppExeName "PrintPilotAgent.exe"

[Setup]
AppId={{8D6B2A1E-5B44-4B8E-9A7C-9E3A1C4D5F10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\PrintPilot
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=PrintPilotAgent-Setup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "..\dist\win-x64\PrintPilotAgent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\win-x64\SumatraPDF.exe"; DestDir: "{app}"; Flags: ignoreversion

[Code]
var
  PairingPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  PairingPage := CreateInputQueryPage(wpSelectDir,
    'Pair This Counter PC with PrintPilot',
    'Enter the 6-digit Pairing Code shown on your PrintPilot Shop Dashboard.',
    'This links all printers attached to this PC automatically. You only do this once.');
  PairingPage.Add('6-Digit Shop Pairing Code:', False);
  PairingPage.Add('PrintPilot Server URL:', False);
  PairingPage.Values[0] := '123456';
  PairingPage.Values[1] := 'http://127.0.0.1:8000';
end;

function GetPairingCode(Param: String): String;
begin
  Result := Trim(PairingPage.Values[0]);
end;

function GetServerUrl(Param: String): String;
begin
  Result := Trim(PairingPage.Values[1]);
end;

[Run]
; 1. Pair shop and save C:\ProgramData\PrintPilot\config.json
Filename: "{app}\{#MyAppExeName}"; Parameters: "--pair ""{code:GetPairingCode}"" --server ""{code:GetServerUrl}"" --mode sumatra --sumatra ""{app}\SumatraPDF.exe"""; StatusMsg: "Pairing shop with PrintPilot..."; Flags: runhidden waituntilterminated
; 2. Register and start Windows Service (auto-starts on every PC reboot)
Filename: "sc.exe"; Parameters: "stop PrintPilotAgent"; Flags: runhidden waituntilterminated
Filename: "sc.exe"; Parameters: "delete PrintPilotAgent"; Flags: runhidden waituntilterminated
Filename: "sc.exe"; Parameters: "create PrintPilotAgent binPath= ""\""{app}\{#MyAppExeName}\"""" start= auto DisplayName= ""PrintPilot Print Agent"""; StatusMsg: "Installing PrintPilot Windows Service..."; Flags: runhidden waituntilterminated
Filename: "sc.exe"; Parameters: "failure PrintPilotAgent reset= 86400 actions= restart/5000/restart/10000/restart/30000"; Flags: runhidden waituntilterminated
Filename: "sc.exe"; Parameters: "start PrintPilotAgent"; StatusMsg: "Starting PrintPilot Print Agent..."; Flags: runhidden waituntilterminated

[UninstallRun]
Filename: "sc.exe"; Parameters: "stop PrintPilotAgent"; Flags: runhidden waituntilterminated
Filename: "sc.exe"; Parameters: "delete PrintPilotAgent"; Flags: runhidden waituntilterminated

; Instalador de Local AI Studio (Inno Setup 6). Se compila con installer\build_installer.ps1.
#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
#define AppName "Local AI Studio"
#define AppExe "LocalAIStudio.exe"
#define AppURL "https://github.com/Terminator2424/local-ai-studio"

[Setup]
AppId={{B7E3F1A2-5C4D-4E8A-9F36-2D1A7C0B5E91}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Edison Gonzalez (Terminator2424)
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\LocalAIStudio
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
LicenseFile=..\LICENSE
OutputDir=Output
OutputBaseFilename=LocalAIStudio-Setup-{#AppVersion}
SetupIconFile=assets\app.ico
WizardImageFile=assets\wizard_164.bmp,assets\wizard_246.bmp,assets\wizard_328.bmp
WizardSmallImageFile=assets\small_55.bmp,assets\small_83.bmp,assets\small_110.bmp
WizardStyle=modern
ShowLanguageDialog=auto
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\Spanish.isl")
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
#endif

[CustomMessages]
english.NoOllama=Ollama was not found on this computer. Local AI Studio needs it for chat, documents and summaries: download it from https://ollama.com/download and then pull the models from Settings.
#if FileExists(CompilerPath + "Languages\Spanish.isl")
spanish.NoOllama=No se encontró Ollama en este equipo. Local AI Studio lo necesita para el chat, los documentos y los resúmenes: descárgalo de https://ollama.com/download y luego baja los modelos desde Ajustes.
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; al actualizar se limpia solo el paquete de librerías; los datos del usuario no se tocan
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\LocalAIStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
function OllamaInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe'))
         or FileExists(ExpandConstant('{commonpf}\Ollama\ollama.exe'));
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and (not OllamaInstalled()) then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + CustomMessage('NoOllama');
end;
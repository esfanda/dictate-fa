; dictate-fa setup. Built by installer/build.py, which passes AppVersion and StageDir.
; Farsi.isl is Inno Setup's unofficial Farsi translation (jrsoftware/issrc, Files/Languages/Unofficial).

#ifndef AppVersion
  #error Build with installer/build.py: it passes AppVersion from installer/VERSION
#endif
#ifndef StageDir
  #define StageDir "..\build\stage\dictate-fa"
#endif

[Setup]
AppId={{6E1B9C7A-2D4F-4A8E-B3C5-91F0D2A7E684}
AppName=dictate-fa
AppVersion={#AppVersion}
AppVerName=dictate-fa {#AppVersion}
AppPublisher=erfandigital.com
AppPublisherURL=https://github.com/esfanda/dictate-fa
AppSupportURL=https://github.com/esfanda/dictate-fa
DefaultDirName={localappdata}\Programs\dictate-fa
DefaultGroupName=dictate-fa
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=dictate-fa-setup
UninstallDisplayName=dictate-fa
UninstallDisplayIcon={app}\dictate-fa.exe
VersionInfoVersion={#AppVersion}
WizardStyle=modern
; Always Persian: most users run Windows in English, so detection would pick the wrong one.
ShowLanguageDialog=no
LanguageDetectionMethod=none
CloseApplications=no
RestartApplications=no

[Languages]
Name: "persian"; MessagesFile: "Farsi.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
english.StartWithWindows=Start dictate-fa when Windows starts
persian.StartWithWindows=اجرای dictate-fa وقتی ویندوز روشن می‌شود
english.RunNow=Start dictate-fa now
persian.RunNow=اجرای dictate-fa بعد از نصب
english.KeepOrDeleteData=Also delete your dictation history, your corrections file and the log? Yes deletes them. No keeps them for a later install.
persian.KeepOrDeleteData=تاریخچه‌ی دیکته‌ها، فهرست اصلاح کلمه‌ها و گزارش برنامه هم پاک شود؟ «بله» همه را پاک می‌کند؛ «خیر» نگه می‌دارد.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startwithwindows"; Description: "{cm:StartWithWindows}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; The older install.bat could leave a startup shortcut to its own copy.
Type: files; Name: "{userstartup}\dictate-fa.lnk"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\dictate-fa"; Filename: "{app}\dictate-fa.exe"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,dictate-fa}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\dictate-fa"; Filename: "{app}\dictate-fa.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\dictate-fa"; Filename: "{app}\dictate-fa.exe"; WorkingDir: "{app}"; Tasks: startwithwindows

[Run]
Filename: "{app}\dictate-fa.exe"; WorkingDir: "{app}"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent

[Code]
const
  AppMutex = 'Local\dictate-fa-single';

// Asks a running copy to quit (dictate-fa-cli --quit sets the quit event), then waits until its
// single-instance mutex is gone, for at most about 15 seconds.
procedure StopRunningApp();
var
  Cli: String;
  ResultCode, Tries: Integer;
begin
  Cli := ExpandConstant('{app}\dictate-fa-cli.exe');
  if FileExists(Cli) then
    Exec(Cli, '--quit', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  for Tries := 1 to 50 do
  begin
    if not CheckForMutexes(AppMutex) then
      Exit;
    Sleep(300);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningApp();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
    StopRunningApp();
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\dictate-fa');
    // A silent uninstall keeps the data; an interactive one asks, and "No" is the default answer.
    if DirExists(DataDir) and (not UninstallSilent) then
      if MsgBox(ExpandConstant('{cm:KeepOrDeleteData}') + #13#10 + DataDir, mbConfirmation,
                MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;

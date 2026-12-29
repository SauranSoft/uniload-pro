; UniLoad Pro installer (Inno Setup 6). Built by scripts/build_exe.py --installer, which passes:
;   AppVersion  - program version (e.g. 15.2.0 or 15.2.0-beta.1)
;   AppNumber   - the same version without the beta suffix (e.g. 15.2.0)
;   SourceDir   - the onedir bundle (dist\UniLoadPro), licenses folder included
;   OutputDir   - where the setup EXE is written (release\)
;
; Installs for the current user only (no administrator rights), into
; %LOCALAPPDATA%\Programs\UniLoad Pro. The program can then update itself without a UAC prompt.
; The Qt/PySide6 DLLs stay separate files in the install folder, so users can replace them
; (LGPL-3.0); the licenses folder is installed next to UniLoadPro.exe.

#ifndef AppNumber
  #error AppNumber is not defined: build with scripts\build_exe.py --installer
#endif
#ifndef AppVersion
  #error AppVersion is not defined: build with scripts\build_exe.py --installer
#endif
#ifndef SourceDir
  #error SourceDir is not defined
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

#define AppName "UniLoad Pro"
#define AppExe "UniLoadPro.exe"
#define Publisher "Саурансофт"

[Setup]
; Never change AppId: Windows uses it to recognise upgrades of the same program
AppId={{3F04C928-4C11-4048-B5F5-7636B1C7D79F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#Publisher}
AppCopyright=© 2026 {#Publisher}
VersionInfoVersion={#AppNumber}.0
VersionInfoCompany={#Publisher}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=UniLoadPro_v{#AppVersion}_Setup_win_amd64
UninstallDisplayIcon={app}\{#AppExe}
; Built by scripts\make_icon.py from uniload_ui\assets\icon.svg
SetupIconFile=..\uniload_ui\assets\uniload.ico
WizardSmallImageFile=wizard_small_55.png,wizard_small_64.png,wizard_small_69.png,wizard_small_83.png,wizard_small_92.png,wizard_small_110.png,wizard_small_138.png
WizardImageFile=wizard_image_164.png,wizard_image_246.png,wizard_image_328.png
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=yes
LanguageDetectionMethod=uilanguage
MissingMessagesWarning=no
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

; English is listed first: Windows languages other than Kazakh and Russian get English,
; the same rule the program itself uses
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "kk"; MessagesFile: "Kazakh.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
en.SelectLanguageLabel=Select the language to use during the installation. UniLoad Pro will also open in this language.
ru.SelectLanguageLabel=Выберите язык установки. UniLoad Pro тоже откроется на этом языке.

[CustomMessages]
kk.KeepUserData=Жүктелген файлдар, тарих пен баптаулар өшірілмейді.
ru.KeepUserData=Скачанные файлы, история и настройки не удаляются.
en.KeepUserData=Downloaded files, history and settings are not deleted.
kk.EraseBrowser=Кірістірілген браузердің деректерін де жою керек пе? Сайттарға кіру деректері, сақталған құпия сөздер, бетбелгілер мен кірген беттер тарихы жойылады.
ru.EraseBrowser=Удалить и данные встроенного браузера? Будут стёрты вход на сайты, сохранённые пароли, закладки и история посещений.
en.EraseBrowser=Delete the data of the built-in browser too? Site logins, saved passwords, bookmarks and visited pages will be erased.
kk.EraseBrowserFailed=Браузер деректері толық жойылмады. Мына қалтаны өзіңіз жойыңыз:
ru.EraseBrowserFailed=Данные браузера удалены не полностью. Удалите эту папку сами:
en.EraseBrowserFailed=Some data of the browser is still there. Please delete this folder yourself:

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Remove the previous version's bundle first, so no stale library is left behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; The program reads this on its first launch to open in the language chosen here
Root: HKCU; Subkey: "Software\Sauransoft"; Flags: uninsdeletekeyifempty
Root: HKCU; Subkey: "Software\Sauransoft\UniLoad Pro"; Flags: uninsdeletekeyifempty
Root: HKCU; Subkey: "Software\Sauransoft\UniLoad Pro"; ValueType: string; ValueName: "InstallLanguage"; ValueData: "{language}"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; An update started from the program runs silently: start the new version afterwards
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  BrowserDir: String;
begin
  if (CurUninstallStep <> usPostUninstall) or UninstallSilent() then
    Exit;
  { The same folder as get_local_data_dir() in uniload_core\storage.py, "browser" inside it }
  BrowserDir := ExpandConstant('{localappdata}\UniLoadPro\browser');
  if DirExists(BrowserDir) then
    if MsgBox(CustomMessage('EraseBrowser'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      if not DelTree(BrowserDir, True, True, True) then
        MsgBox(CustomMessage('EraseBrowserFailed') + #13#10 + BrowserDir, mbError, MB_OK);
  MsgBox(CustomMessage('KeepUserData'), mbInformation, MB_OK);
end;

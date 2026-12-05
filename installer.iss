; Build with Inno Setup 7: ISCC.exe installer.iss
#ifndef ReaderAppId
  #define ReaderAppId "QuietReader.OfflineReader"
#endif
#ifndef ReaderName
  #define ReaderName "Quiet Reader"
#endif
#ifndef OutputName
  #define OutputName "Quiet Reader Setup"
#endif

[Setup]
AppId={#ReaderAppId}
AppName={#ReaderName}
AppVersion=1.2.2
AppVerName={#ReaderName}
VersionInfoVersion=1.2.2.0
DefaultDirName={localappdata}\Programs\Quiet Reader
DefaultGroupName={#ReaderName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
WizardSizePercent=110
WizardSmallImageFile=compiler:WizClassicSmallImage.bmp
SetupIconFile=assets\book.ico
UninstallDisplayIcon={app}\Quiet Reader.exe
UninstallDisplayName={#ReaderName}
SetupMutex=QuietReaderSetup-{#ReaderAppId}
DisableWelcomePage=no
; Offer a folder on first install; upgrades reuse the registered location.
DisableDirPage=auto
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=no
AllowNoIcons=yes
CloseApplications=yes
RestartApplications=no
Compression=lzma2/ultra64
SolidCompression=yes
OutputDir=.
OutputBaseFilename={#OutputName}

[Messages]
SelectDirDesc=Where should Quiet Reader be installed?
SelectDirLabel3=Keep the suggested folder, or choose a folder you can write to on another drive. Click Browse to choose a location.
WelcomeLabel1=Welcome to Quiet Reader
WelcomeLabel2=A quiet place for your books and documents.%n%nSetup installs everything you need for PDF, EPUB, Word DOCX and more. No Python, account or programming tools are needed.%n%nYou can remove Quiet Reader later from Windows Settings > Apps. Your original books stay where they are.
FinishedLabel=Quiet Reader is ready.%n%nOpen the app, choose your books folder, and start reading.

[Tasks]
Name: desktopicon; Description: "Add a desktop shortcut"; GroupDescription: "Quick access:"

[Files]
Source: "release-stage\Quiet Reader\Quiet Reader.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "release-stage\Quiet Reader\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "release-stage\Quiet Reader\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "release-stage\Quiet Reader\NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "release-stage\Quiet Reader\Quick Start.html"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#ReaderName}"; Filename: "{app}\Quiet Reader.exe"; WorkingDir: "{app}"
Name: "{group}\Quick start"; Filename: "{app}\Quick Start.html"
Name: "{group}\Uninstall {#ReaderName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#ReaderName}"; Filename: "{app}\Quiet Reader.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Quiet Reader.exe"; Description: "Open Quiet Reader"; Flags: nowait postinstall skipifsilent

[Code]
var
  RemoveReadingData: Boolean;

function GetFileAttributesW(lpFileName: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function ReaderMutex(Param: String): String;
begin
  Result := 'Local\QuietReader-' + GetSHA256OfString(UTF8Encode(Lowercase(RemoveBackslash(ExpandConstant('{app}')))));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if CheckForMutexes(ReaderMutex('')) then
    Result := 'Please close Quiet Reader, then try again. Your reading position will be saved.';
end;

function InitializeUninstall: Boolean;
begin
  Result := not CheckForMutexes(ReaderMutex(''));
  if not Result then
    SuppressibleMsgBox('Please close Quiet Reader before uninstalling it, then try again. Your reading position will be saved.', mbError, MB_OK, IDOK);
end;

function PlainDirectory(Path: String): Boolean;
var Attributes: LongWord;
begin
  Attributes := GetFileAttributesW(Path);
  Result := (Attributes <> $FFFFFFFF) and ((Attributes and $400) = 0) and DirExists(Path);
end;

function OwnedCacheName(Name: String): Boolean;
var I: Integer; Suffix: String;
begin
  Result := False;
  if Length(Name) < 28 then exit;
  for I := 1 to 24 do
    if Pos(Name[I], '0123456789abcdef') = 0 then exit;
  Suffix := Copy(Name, 25, Length(Name));
  Result := (Suffix = '.epub') or (Suffix = '.html') or (Suffix = '.pdf') or
    (Suffix = '.png') or (Suffix = '.notes.txt') or (Suffix = '.tmp');
end;

procedure CleanReadingData;
var AppDir, DataDir, CacheDir: String; FileInfo: TFindRec;
begin
  AppDir := RemoveBackslash(ExpandConstant('{app}'));
  DataDir := AppDir + '\data';
  CacheDir := DataDir + '\cache';
  { Only known app files; never recursively delete a user-chosen directory. }
  if not PlainDirectory(AppDir) or not PlainDirectory(DataDir) then exit;
  if PlainDirectory(CacheDir) then begin
    if FindFirst(CacheDir + '\*', FileInfo) then begin
      try
        repeat
          if ((FileInfo.Attributes and ($10 or $400)) = 0) and OwnedCacheName(FileInfo.Name) then
            DeleteFile(CacheDir + '\' + FileInfo.Name);
        until not FindNext(FileInfo);
      finally
        FindClose(FileInfo);
      end;
    end;
    RemoveDir(CacheDir);
  end;
  DeleteFile(DataDir + '\.quiet-reader.lock');
  if RemoveReadingData then begin
    DeleteFile(DataDir + '\reading.json');
    DeleteFile(DataDir + '\reading.tmp');
    if FindFirst(DataDir + '\reading-before-update-*.json', FileInfo) then begin
      try
        repeat
          if (FileInfo.Attributes and ($10 or $400)) = 0 then
            DeleteFile(DataDir + '\' + FileInfo.Name);
        until not FindNext(FileInfo);
      finally
        FindClose(FileInfo);
      end;
    end;
  end;
  RemoveDir(DataDir);
  RemoveDir(AppDir);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then begin
    { Unattended uninstall keeps notes unless removal was explicitly requested. }
    RemoveReadingData := ExpandConstant('{param:REMOVEREADINGDATA|0}') = '1';
    if not UninstallSilent then
      RemoveReadingData := MsgBox('Also remove your bookmarks, notes, categories and reading history?' + #13#10 + #13#10 +
        'Yes: remove the saved reading data.' + #13#10 +
        'No: keep it for a future reinstall.' + #13#10 + #13#10 +
        'Your original books will not be deleted.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end;
  if CurUninstallStep = usPostUninstall then CleanReadingData;
end;

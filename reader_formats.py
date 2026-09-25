"""Local format adapters. Conversion never edits the source document."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time


OFFICE_FORMATS = {'.doc', '.odt', '.rtf', '.ppt', '.pptx', '.odp'}
IMAGE_FORMATS = {'.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff', '.gif', '.webp', '.svg'}
NATIVE_FORMATS = {'.pdf', '.epub', '.azw3', '.azw', '.mobi', '.fb2', '.cbz', '.txt',
                  '.md', '.markdown', '.html', '.htm', '.xhtml', '.xps', '.oxps'}
FORMATS = NATIVE_FORMATS | OFFICE_FORMATS | IMAGE_FORMATS | {'.docx'}
CONVERTED_FORMATS = OFFICE_FORMATS | {'.docx'}


@dataclass
class PreparedFile:
    path: Path
    note: str = ''
    details: str = ''


def find_libreoffice():
    for candidate in (os.environ.get('QUIET_READER_LIBREOFFICE'), shutil.which('soffice'),
                      r'C:\Program Files\LibreOffice\program\soffice.com',
                      r'C:\Program Files (x86)\LibreOffice\program\soffice.com'):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def cache_path(source, cache, extension, variant):
    source = Path(source).resolve()
    stat = source.stat()
    token = hashlib.sha256(f'{variant}:{source}:{stat.st_size}:{stat.st_mtime_ns}'.encode()).hexdigest()[:24]
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    return cache / (token + extension)


def prepare_docx(source, cache):
    import mammoth

    target = cache_path(source, cache, '.html', 'docx-reading-v1')
    notes = target.with_suffix('.notes.txt')
    if not target.exists():
        with open(source, 'rb') as stream:
            result = mammoth.convert_to_html(stream, external_file_access=False)
        css = '''body { font-family: serif; margin: 28px; line-height: 1.5; }
                 p { margin: 0 0 0.8em; } h1,h2,h3 { page-break-after: avoid; }
                 img { max-width: 100%; height: auto; } table { border-collapse: collapse; width: 100%; }
                 td,th { border: 1px solid #999; padding: 5px; }'''
        content = ('<!doctype html><html><head><meta charset="utf-8"/><title>'
                   + html.escape(Path(source).stem) + '</title><style>' + css
                   + '</style></head><body>' + result.value + '</body></html>')
        # MuPDF renders static HTML; it does not execute JavaScript or open hyperlinks.
        staged = target.with_suffix('.tmp')
        staged.write_text(content, encoding='utf-8')
        notes.write_text('\n'.join(m.message for m in result.messages), encoding='utf-8')
        staged.replace(target)
    details = ('Word reading view preserves body text, headings, lists, tables, and supported images. '
               'Headers, footers, complex drawings, equations, and original pagination may differ. '
               'For exact page layout, export the document to PDF in Word or LibreOffice.')
    if notes.exists() and notes.stat().st_size:
        details += '\n\nConversion notes:\n' + notes.read_text(encoding='utf-8')
    return PreparedFile(target, 'Word reading view · text can be resized', details)


def prepare_office(source, cache, cancelled=None):
    target = cache_path(source, cache, '.pdf', 'office-layout-v1')
    if target.exists():
        return PreparedFile(target, 'Document page layout · use A − / A + to zoom')
    executable = find_libreoffice()
    if not executable:
        raise ValueError('This file type needs LibreOffice installed on this PC. '
                         'You can also save it as PDF or DOCX and open that copy.')
    cancelled = cancelled or threading.Event()
    with tempfile.TemporaryDirectory(prefix='quiet-office-') as temp:
        working = Path(temp)
        profile = working / 'profile'
        user = profile / 'user'
        user.mkdir(parents=True)
        # Isolate this conversion from the user's office session and disable macros/link updates.
        (user / 'registrymodifications.xcu').write_text('''<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
</oor:items>''', encoding='utf-8')
        command = [executable, '-env:UserInstallation=' + profile.as_uri(), '--headless',
                   '--nologo', '--nodefault', '--norestore', '--convert-to', 'pdf',
                   '--outdir', str(working), str(Path(source).resolve())]
        with open(working / 'conversion.log', 'wb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=log,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 90
            try:
                while process.poll() is None:
                    if cancelled.wait(.1):
                        raise InterruptedError('Opening cancelled.')
                    if time.monotonic() > deadline:
                        raise TimeoutError('Document conversion took too long. Try saving the file as PDF.')
            finally:
                if process.poll() is None:
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
                    else:
                        process.kill()
                    process.wait(timeout=10)
        result = working / (Path(source).stem + '.pdf')
        if not result.exists() or not result.stat().st_size:
            raise ValueError('LibreOffice could not read this document. It may be password-protected '
                             'or damaged. Save an unlocked PDF copy and open it here.')
        staged = target.with_suffix('.tmp')
        shutil.copyfile(result, staged)
        staged.replace(target)
    return PreparedFile(target, 'Document page layout · use A − / A + to zoom')


def prepare_file(source, cache, cancelled=None):
    suffix = Path(source).suffix.lower()
    if suffix == '.docx':
        return prepare_docx(source, cache)
    if suffix in OFFICE_FORMATS:
        return prepare_office(source, cache, cancelled)
    if suffix == '.webp':
        from PIL import Image
        target = cache_path(source, cache, '.png', 'webp-still-v1')
        if not target.exists():
            with Image.open(source) as image:
                image.convert('RGBA').save(target, format='PNG')
        return PreparedFile(target, 'Image reading view · animated images show their first frame')
    return PreparedFile(Path(source))

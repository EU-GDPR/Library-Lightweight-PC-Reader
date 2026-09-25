"""Build a clean Windows release from an explicit public-file list."""
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

BASE = Path(__file__).resolve().parent
STAGE = BASE / 'release-stage' / 'Quiet Reader'
PUBLIC_FILES = ['.gitignore', 'README.md', 'LICENSE', 'NOTICES.txt', 'Quick Start.html',
                'requirements.txt', 'Quiet Reader.spec', 'installer.iss', 'package_release.py',
                'reader.py', 'reader_formats.py', 'reader_scroll.py', 'reader_saved.py',
                'reader_runtime.py', 'reader_appearance.py', 'assets/book.ico', 'assets/reader.png',
                'tests/__init__.py', 'tests/test_reader.py', 'tests/test_reading_features.py',
                'tests/test_runtime.py', 'tests/test_appearance.py']
DEPENDENCIES = ['PyMuPDF', 'Pillow', 'mobi', 'mammoth', 'cobble', 'loguru',
                'standard-imghdr', 'win32-setctime', 'colorama']


def public_path(name):
    path = BASE / name
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(BASE):
        raise SystemExit(f'Missing or unsafe public file: {name}')
    return path


def source_archive():
    cache = BASE / 'source-cache'
    cache.mkdir(exist_ok=True)
    records = []
    # Exact upstream archives include their own sources, licenses and build instructions.
    for name in DEPENDENCIES + ['pyinstaller']:
        version = metadata.version(name)
        with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json', timeout=60) as response:
            info = json.load(response)
        source = next(item for item in info['urls'] if item['packagetype'] == 'sdist')
        filename = source['filename']
        if Path(filename).name != filename:
            raise SystemExit('Unsafe upstream filename')
        path = cache / filename
        expected = source['digests']['sha256']
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            print(f'Downloading {name} {version} source', flush=True)
            with urllib.request.urlopen(source['url'], timeout=120) as response, path.open('wb') as target:
                shutil.copyfileobj(response, target)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f'Source checksum mismatch: {filename}')
        records.append(dict(name=name, version=version, filename=filename, url=source['url'], sha256=expected))
    import pymupdf
    mupdf_version = pymupdf.version[1]
    filename = f'mupdf-{mupdf_version}-source.tar.gz'
    url = f'https://mupdf.com/downloads/archive/{filename}'
    path = cache / filename
    if not path.is_file():
        print(f'Downloading MuPDF {mupdf_version} source', flush=True)
        with urllib.request.urlopen(url, timeout=120) as response, path.open('wb') as target:
            shutil.copyfileobj(response, target)
    with tarfile.open(path) as source:
        if not any(n.endswith('/include/mupdf/fitz/version.h') for n in source.getnames()):
            raise SystemExit('MuPDF archive does not contain the expected source tree')
    records.append(dict(name='MuPDF', version=mupdf_version, filename=filename, url=url,
                        sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    destination = BASE / 'Quiet Reader - Source.zip'
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in PUBLIC_FILES:
            archive.write(public_path(name), 'Quiet Reader/' + name)
        for record in records:
            archive.write(cache / record['filename'], 'upstream/' + record['filename'], compress_type=zipfile.ZIP_STORED)
        archive.writestr('upstream/manifest.json', json.dumps(records, indent=2) + '\n')
        archive.writestr('BUILD.txt', 'Quiet Reader 1.2.0\n\nWindows x64; Python 3.12 with Tkinter; PyInstaller 6.22.2; Inno Setup 7.1.0.\n'
                         'From Quiet Reader/: pip install -r requirements.txt\n'
                         'pip install pyinstaller==6.22.2\n'
                         'python package_release.py --build --compiler "path/to/ISCC.exe"\n\n'
                         'upstream/ contains the exact dependency source distributions, including their\n'
                         'build instructions. MuPDF source is included separately. No upstream\n'
                         'code was modified. Python and Tcl/Tk are standard runtime components.\n')
    report(destination)


def report(path):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise SystemExit(f'Archive verification failed: {path.name}')
    print(f'{path.name}: {path.stat().st_size / 1024**2:.1f} MB', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', action='store_true', help='Build the Windows executable')
    parser.add_argument('--sources', action='store_true', help='Create the source release, downloading upstream source archives')
    parser.add_argument('--compiler', type=Path, help='Path to Inno Setup 7 ISCC.exe')
    args = parser.parse_args()
    for name in PUBLIC_FILES:
        public_path(name)
    if args.build:
        if STAGE.exists():
            raise SystemExit('release-stage/Quiet Reader already exists. Move it aside before building; it may contain reading data.')
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath',
                        str(BASE / 'release-stage'), str(BASE / 'Quiet Reader.spec')], cwd=BASE, check=True)
    if (STAGE / 'Quiet Reader.exe').is_file():
        allowed = {'Quiet Reader.exe', '_internal', 'Quick Start.html', 'LICENSE', 'NOTICES.txt'}
        if any(p.name not in allowed for p in STAGE.iterdir()):
            raise SystemExit('Unexpected files in release stage; refusing to distribute them.')
        for name in ('Quick Start.html', 'LICENSE', 'NOTICES.txt'):
            shutil.copy2(BASE / name, STAGE / name)
        destination = BASE / 'Quiet Reader - Windows.zip'
        with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in STAGE.rglob('*'):
                if path.is_symlink() or not path.resolve().is_relative_to(STAGE.resolve()):
                    raise SystemExit(f'Unsafe release path: {path}')
                if path.is_file():
                    relative = path.relative_to(STAGE)
                    if any(part.casefold() in {'data', 'books', 'checks', 'library-review', '.codex', '.git'} for part in relative.parts):
                        raise SystemExit(f'Private folder in release: {relative}')
                    archive.write(path, Path('Quiet Reader') / relative)
        report(destination)
        if args.compiler:
            subprocess.run([str(args.compiler.resolve()), str(BASE / 'installer.iss')], cwd=BASE, check=True)
    elif not args.sources:
        raise SystemExit('No executable found. Use --build first.')
    if args.sources:
        source_archive()


if __name__ == '__main__':
    main()

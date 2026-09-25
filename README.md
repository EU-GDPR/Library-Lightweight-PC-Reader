# Quiet Reader

A small, offline Windows reader for books and documents. Paper and original-color
views, night mode, continuous scrolling, categories, bookmarks and page-linked notes.

![Quiet Reader with paper view and page-linked notes](assets/reader.png)

## Install
Download **Quiet Reader Setup.exe** from [Releases](https://github.com/EU-GDPR/Library-Lightweight-PC-Reader/releases). Run it and choose a folder.
Windows 10/11, 64-bit. No Python or account needed.
This initial release is unsigned; Windows may show an unknown-publisher or SmartScreen warning.

For a portable copy, extract **Quiet Reader - Windows.zip** and open
**Quiet Reader.exe**. Keep the whole folder together.

## Read
Choose a books folder or open a file. Subfolders are included; uncheck **Subfolders** for just the selected folder.
The folder picker shows folders only; books appear after selecting one. Use the arrow keys or scroll.
**Appearance** adjusts the page. **F9** hides controls; **F11** fills the screen.
**Ctrl+B** adds a bookmark; **Ctrl+N** adds a note. Both appear in **Saved places**.
Your position saves automatically. Books stay unchanged and on your PC.

Supports PDF, EPUB, DRM-free Kindle, DOCX, text, Markdown, HTML and images.
Older Office formats need LibreOffice. DOCX uses a reading layout.

## Uninstall
Windows **Settings → Apps → Quiet Reader → Uninstall**. Choose whether to keep
notes and bookmarks. Original books stay untouched.
For the portable copy, delete its folder; keep its `data` folder to save your notes.

## Develop
Python 3.12 with Tkinter: `pip install -r requirements.txt`, then `python reader.py`.
Test: `python -m unittest discover -s tests -t .`.
Build: install `pyinstaller==6.22.2`, then run
`python package_release.py --build --sources --compiler "path/to/ISCC.exe"` (Inno Setup 7).

AGPL-3.0. See LICENSE and NOTICES.txt. Publish the generated Source ZIP beside binary releases.

"""Quiet Reader — a small, offline, portable bookshelf for Windows."""
from __future__ import annotations

import hashlib
import json
import os
from bisect import bisect_right
from itertools import groupby
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import uuid

import pymupdf as fitz
from PIL import Image, ImageOps, ImageTk
from reader_formats import FORMATS, CONVERTED_FORMATS, prepare_file
from reader_scroll import ContinuousPages
from reader_saved import SavedPlacesMixin
from reader_runtime import hold_install_mutex, profile_session
from reader_appearance import AppearanceMixin, PALETTES, page_appearance

BASE = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
VERSION = '1.2.2'
DEFAULT_CATEGORIES = ['EU', 'Economics', 'Politics', 'Data Science', 'Business & Management',
                      'Accounting & Finance', 'Cybersecurity', 'Philosophy', 'Society',
                      'Personal Development', 'Fiction & Fantasy', 'Sci-fi']


def library_title(path, state):
    return state.get('display_title') or state.get('title') or Path(path).stem.replace('_', ' ')


def library_category(state):
    return state.get('category') or 'Uncategorized'


def shelf_paths(paths, store, query='', category='All categories', sort='Title'):
    """Filtering and sorting use saved metadata; opening every file is unnecessary."""
    query = query.casefold()
    result = []
    for path in paths:
        state = store.book(path)
        text = ' '.join((path.stem, library_title(path, state), state.get('author', ''), library_category(state)))
        if query not in text.casefold():
            continue
        if category != 'All categories' and library_category(state) != category:
            continue
        result.append(path)
    def key(path):
        state = store.book(path)
        title = library_title(path, state).casefold()
        if sort == 'Category':
            return (library_category(state).casefold(), title, str(path).casefold())
        if sort == 'Author':
            return (state.get('author', '').casefold(), title, str(path).casefold())
        if sort == 'File type':
            return (path.suffix.lower(), title, str(path).casefold())
        if sort == 'Recently read':
            return (-state.get('last_opened', 0), title, str(path).casefold())
        return (title, str(path).casefold())
    return sorted(result, key=key)


def book_key(path):
    return hashlib.sha256(str(Path(path).resolve()).casefold().encode()).hexdigest()[:24]


def scan_folder(folder, recursive=False):
    """List paths only; do not parse every book just to show a shelf."""
    root = Path(folder)
    found = []
    if recursive:
        for directory, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            found.extend(Path(directory) / name for name in files
                         if Path(name).suffix.lower() in FORMATS)
    else:
        found = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in FORMATS]
    return sorted(found, key=lambda p: p.name.casefold())


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.file = self.directory / 'reading.json'
        self.path_keys = {}
        try:
            self.data = json.loads(self.file.read_text(encoding='utf-8'))
            if not isinstance(self.data, dict) or not isinstance(self.data.get('books', {}), dict):
                raise ValueError('Invalid settings')
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault('books', {})

    def book(self, path):
        key = self.path_keys.get(path)
        if key is None:
            key = self.path_keys[path] = book_key(path)
        if not isinstance(self.data['books'].get(key), dict):
            self.data['books'][key] = {}
        return self.data['books'][key]

    def categories(self):
        names = set(DEFAULT_CATEGORIES) | set(self.data.get('categories', []))
        names.update(b.get('category') for b in self.data['books'].values() if isinstance(b, dict))
        return sorted((name for name in names if name), key=str.casefold)

    def set_category(self, path, category):
        category = category.strip()[:80]
        if category == 'All categories':
            raise ValueError('Please choose a category name other than "All categories".')
        if category == 'Uncategorized':
            category = ''
        self.book(path)['category'] = category
        self.data['categories'] = sorted(set(self.categories()) | ({category} if category else set()), key=str.casefold)
        self.save()

    def import_catalog(self, folder):
        """Seed curated metadata once; later user edits take precedence on refresh."""
        root = Path(folder).resolve()
        manifest = root / '.quiet-reader-library.json'
        if not manifest.is_file():
            return
        catalog = json.loads(manifest.read_text(encoding='utf-8-sig'))
        if not isinstance(catalog, dict) or not isinstance(catalog.get('books', []), list):
            raise ValueError('Invalid library catalog')
        for entry in catalog.get('books', []):
            if not isinstance(entry, dict) or not isinstance(entry.get('file'), str):
                continue
            path = (root / entry['file']).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                continue
            state = self.book(path)
            for field in ('category', 'display_title', 'author'):
                if isinstance(entry.get(field), str):
                    state.setdefault(field, entry[field])
            state['path'] = str(path)

    def save(self):
        staging = self.file.with_suffix('.tmp')
        staging.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding='utf-8')
        staging.replace(self.file)


class Book:
    def __init__(self, path, cache, prepared=None):
        self.path = Path(path).resolve()
        prepared = prepared or prepare_file(self.path, cache)
        source = prepared.path
        self.note, self.details = prepared.note, prepared.details
        if source.suffix.lower() in {'.azw3', '.azw', '.mobi'}:
            from mobi.kindleunpack import unpackBook
            stat = source.stat()
            token = hashlib.sha256(f'{source}:{stat.st_size}:{stat.st_mtime_ns}'.encode()).hexdigest()[:24]
            cached = Path(cache) / (token + '.epub')
            if not cached.exists():
                Path(cache).mkdir(parents=True, exist_ok=True)
                # Owned temporary folder is cleaned up even when decoding fails.
                with tempfile.TemporaryDirectory(prefix='quiet-reader-') as temp:
                    unpackBook(str(source), temp, epubver='A')
                    epubs = list(Path(temp).rglob('*.epub'))
                    if epubs:
                        shutil.copyfile(epubs[0], cached)
            # Older MOBI uses MuPDF directly; KF8 must use its full EPUB content.
            if cached.exists():
                source = cached
            elif self.path.suffix.lower() == '.azw3':
                raise ValueError('This AZW3 could not be decoded. Try a DRM-free EPUB copy.')
        filetype = {'.azw': 'mobi', '.mobi': 'mobi', '.markdown': 'md',
                    '.htm': 'html', '.xhtml': 'html', '.oxps': 'xps'}.get(source.suffix.lower())
        self.doc = fitz.open(source, filetype=filetype)
        self.title = (self.doc.metadata or {}).get('title') or self.path.stem
        self.fontsize = 16
        self.page = 0

    def layout(self, size):
        mark = None
        if self.doc.is_reflowable and self.doc.page_count:
            mark = self.doc.make_bookmark(self.doc.location_from_page_number(self.page))
        self.fontsize = size
        if self.doc.is_reflowable:
            self.doc.layout(width=540, height=760, fontsize=size)
            if mark is not None:
                location = self.doc.find_bookmark(mark)
                if location:
                    self.page = self.doc.page_number_from_location(location)
        self.page = min(self.page, max(0, self.doc.page_count - 1))

    def image(self, width, height, theme='Paper', zoom=1, page_number=None, **appearance):
        page = self.doc[self.page if page_number is None else page_number]
        scale = min(width / page.rect.width, height / page.rect.height) * zoom
        scale = min(4, max(.15, scale))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
        im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
        return page_appearance(im, theme, **appearance)

    def close(self):
        self.doc.close()


class Reader(AppearanceMixin, SavedPlacesMixin, tk.Tk):
    def __init__(self, data_dir=None):
        super().__init__()
        self.title('Quiet Reader')
        icon = Path(getattr(sys, '_MEIPASS', BASE)) / 'assets' / 'book.ico'
        if icon.is_file():
            self.iconbitmap(str(icon))
        self.geometry('1120x840')
        self.minsize(980, 620)
        self.configure(bg='#f4f2ec')
        self.store = Store(data_dir or os.environ.get('QUIET_READER_DATA', BASE / 'data'))
        self.book = None
        self.paths = []
        self._resize_job = None
        self._photo = None
        self._full = False
        self.focus_reading = False
        self._opening = False
        self._page_offset = 0.0
        self._position_job = None
        self._pending_place = None
        self.saved_tab = 'Bookmarks'
        self.shelf_view = 'Books'
        self.saved_file = None
        self.reading_mode = tk.StringVar(value=self.store.data.get('reading_mode', 'Pages'))
        if self.reading_mode.get() not in ('Pages', 'Continuous'):
            self.reading_mode.set('Pages')
        self.bookmarks_visible = bool(self.store.data.get('bookmarks_visible', False))
        self.theme = tk.StringVar(value=self.store.data.get('theme', 'Paper'))
        if self.theme.get() == 'White':
            self.theme.set('Original')
        if self.theme.get() not in PALETTES:
            self.theme.set('Paper')
        self.warmth = tk.DoubleVar(value=max(0, min(100, float(self.store.data.get('paper_warmth', 45)))))
        self.texture = tk.BooleanVar(value=self.store.data.get('paper_texture', False))
        self.keep_colors = tk.BooleanVar(value=self.store.data.get('keep_colors', True))
        self.query = tk.StringVar()
        self.query.trace_add('write', lambda *_: self.fill_shelf())
        self.category_filter = tk.StringVar(value=self.store.data.get('category_filter', 'All categories'))
        self.sort_order = tk.StringVar(value=self.store.data.get('sort_order', 'Category'))
        self.recursive = tk.BooleanVar(value=self.store.data.get('recursive', True))
        self.zoom = 1.0
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('TButton', font=('Segoe UI', 10), padding=(10, 7), background='#f4f2ec',
                        foreground='#3f5040', bordercolor='#d8dbd1', lightcolor='#f4f2ec', darkcolor='#f4f2ec', relief='flat')
        style.map('TButton', background=[('active', '#e7ecdf')], foreground=[('disabled', '#a2a69d')])
        style.configure('Selected.TButton', background='#53684d', foreground='#fffdf5', bordercolor='#53684d',
                        lightcolor='#53684d', darkcolor='#53684d')
        style.map('Selected.TButton', background=[('active', '#465c40')], foreground=[('active', '#fffdf5')])
        style.configure('TCombobox', padding=5, fieldbackground='#fbfaf6', background='#f4f2ec',
                        foreground='#3f5040', arrowcolor='#53684d', bordercolor='#d8dbd1')
        style.map('TCombobox', fieldbackground=[('readonly', '#fbfaf6')])
        style.configure('TScrollbar', background='#d9ddd2', troughcolor='#f4f2ec', bordercolor='#f4f2ec',
                        lightcolor='#d9ddd2', darkcolor='#d9ddd2', arrowcolor='#65735e')
        style.configure('TRadiobutton', background='#f4f2ec', foreground='#3f5040', font=('Segoe UI', 10))
        style.configure('TCheckbutton', background='#f4f2ec', foreground='#3f5040', font=('Segoe UI', 10))
        self.protocol('WM_DELETE_WINDOW', self.shutdown)
        self.bind('<Right>', lambda e: self.key_turn(e, 1))
        self.bind('<Left>', lambda e: self.key_turn(e, -1))
        self.bind('<Down>', lambda e: self.key_turn(e, 1))
        self.bind('<Up>', lambda e: self.key_turn(e, -1))
        self.bind('<Next>', lambda e: self.key_turn(e, 1))
        self.bind('<Prior>', lambda e: self.key_turn(e, -1))
        self.bind('<space>', lambda e: self.key_turn(e, 1))
        self.bind('<Control-b>', lambda e: self.add_bookmark())
        self.bind('<Control-n>', lambda e: self.edit_note())
        self.bind('<Control-o>', lambda e: self.choose_folder())
        self.bind('<F11>', self.fullscreen)
        self.bind('<F9>', self.toggle_focus)
        self.bind('<Escape>', self.escape)
        self.build_shelf()
        self.build_reader()
        self.show_shelf()
        self.after(80, self.refresh)

    def build_shelf(self):
        self.shelf = tk.Frame(self, bg='#f4f2ec')
        head = tk.Frame(self.shelf, bg='#f4f2ec')
        head.pack(fill='x', padx=36, pady=(22, 12))
        tk.Label(head, text='QUIET READER', font=('Segoe UI', 10, 'bold'), fg='#64715a', bg='#f4f2ec').pack(anchor='w')
        line = tk.Frame(head, bg='#f4f2ec')
        line.pack(fill='x', pady=(8, 0))
        self.library_heading = tk.Label(line, text='Your bookshelf', font=('Georgia', 25), fg='#2b332b', bg='#f4f2ec')
        self.library_heading.pack(side='left')
        ttk.Button(line, text='Choose folder', command=self.choose_folder).pack(side='right')
        ttk.Button(line, text='Open a book', command=self.choose_file).pack(side='right', padx=8)
        shortcuts = tk.Frame(head, bg='#f4f2ec')
        shortcuts.pack(fill='x', pady=(14, 0))
        self.books_tab = ttk.Button(shortcuts, text='Books', command=lambda: self.change_home_view('Books'))
        self.books_tab.pack(side='left')
        self.saved_home_button = ttk.Button(shortcuts, text='Saved places', command=lambda: self.change_home_view('Saved places'))
        self.saved_home_button.pack(side='left', padx=8)
        self.resume_button = ttk.Button(shortcuts, text='Continue reading →', command=self.resume_last_book)
        ttk.Button(shortcuts, text='Help & files', command=self.home_links).pack(side='right')
        self.folder_label = tk.Label(head, text='A little space for a good book.', anchor='w', font=('Segoe UI', 10), fg='#787b72', bg='#f4f2ec')
        self.folder_label.pack(fill='x', pady=(10, 0))
        filters = tk.Frame(self.shelf, bg='#f4f2ec')
        filters.pack(fill='x', padx=36, pady=(0, 12))
        tk.Label(filters, text='Search', bg='#f4f2ec', fg='#555d50', font=('Segoe UI', 10)).pack(side='left', padx=(0, 10))
        ttk.Entry(filters, textvariable=self.query, width=23).pack(side='left', ipady=5)
        grouping = filters
        self.category_select = ttk.Combobox(grouping, textvariable=self.category_filter, state='readonly', width=22)
        self.category_select.pack(side='left', padx=(14, 0))
        self.category_select.bind('<<ComboboxSelected>>', self.change_shelf_view)
        tk.Label(grouping, text='Sort', bg='#f4f2ec', fg='#555d50', font=('Segoe UI', 10)).pack(side='left', padx=(14, 8))
        sorter = ttk.Combobox(grouping, textvariable=self.sort_order, state='readonly',
                              values=['Recently read', 'Title', 'Category', 'Author', 'File type'], width=13)
        sorter.pack(side='left')
        sorter.bind('<<ComboboxSelected>>', self.change_shelf_view)
        ttk.Button(filters, text='Refresh', command=self.refresh).pack(side='right')
        tk.Checkbutton(filters, text='Subfolders', variable=self.recursive, command=self.refresh, bg='#f4f2ec', activebackground='#f4f2ec',
                       fg='#555d50', font=('Segoe UI', 10)).pack(side='right', padx=12)
        info = tk.Frame(self.shelf, bg='#f4f2ec')
        info.pack(fill='x', padx=42, pady=(0, 5))
        self.library_count = tk.Label(info, text='', bg='#f4f2ec', fg='#787b72', font=('Segoe UI', 9))
        self.library_count.pack(side='right')
        self.update_category_choices()
        area = tk.Frame(self.shelf, bg='#f4f2ec')
        area.pack(fill='both', expand=True, padx=30)
        self.shelf_canvas = tk.Canvas(area, bg='#f4f2ec', highlightthickness=0)
        bar = ttk.Scrollbar(area, command=self.shelf_canvas.yview)
        bar.pack(side='right', fill='y')
        self.shelf_canvas.pack(side='left', fill='both', expand=True)
        self._shelf_rows = []
        self._row_tops = []
        self._visible_rows = {}
        def scrolled(first, last):
            bar.set(first, last)
            self.paint_shelf_rows()
        self.shelf_canvas.configure(yscrollcommand=scrolled)
        self.cards = tk.Frame(self.shelf_canvas, bg='#f4f2ec')
        self.cards_id = self.shelf_canvas.create_window(0, 0, window=self.cards, anchor='nw')
        self.cards.bind('<Configure>', lambda e: self._size_static_shelf())
        self.shelf_canvas.bind('<Configure>', self.shelf_resize)
        self.bind_all('<MouseWheel>', self.wheel)
        self.shelf_footer = tk.Label(self.shelf, text='Your books. Your pace. Everything stays on this PC.', bg='#f4f2ec', fg='#787b72', font=('Segoe UI', 9))
        self.shelf_footer.pack(pady=15)
        self.columns = 0

    def build_reader(self):
        self.reading = tk.Frame(self, bg='#e7e3d9')
        self.reader_top = top = tk.Frame(self.reading, bg='#f4f2ec')
        top.pack(fill='x')
        ttk.Button(top, text='‹  Library', command=self.show_shelf).pack(side='left', padx=12, pady=10)
        self.title_label = tk.Label(top, text='', anchor='w', font=('Segoe UI', 11), bg='#f4f2ec', fg='#33382e')
        self.title_label.pack(side='left', fill='x', expand=True, padx=8)
        self.bookmarks_button = ttk.Button(top, text='Bookmarks (0)', command=self.toggle_bookmarks_panel)
        self.bookmarks_button.pack(side='right', padx=10)
        self.mark_button = ttk.Button(top, text='+ Bookmark', command=self.add_bookmark)
        self.mark_button.pack(side='right')
        ttk.Button(top, text='+ Note', command=self.edit_note).pack(side='right', padx=6)
        self.reader_tools = tools = tk.Frame(self.reading, bg='#f4f2ec')
        tools.pack(fill='x')
        ttk.Button(tools, text='Contents', command=self.navigation).pack(side='left', padx=(12, 4), pady=(0, 8))
        ttk.Button(tools, text='Appearance', command=self.show_appearance).pack(side='left', pady=(0, 8))
        self.size_label = tk.Label(tools, text='', bg='#f4f2ec', fg='#74796c', font=('Segoe UI', 9))
        self.size_label.pack(side='left', padx=12)
        ttk.Button(tools, text='Category…', command=lambda: self.edit_category(self.book.path) if self.book else None).pack(side='left', padx=5, pady=(0, 8))
        ttk.Button(tools, text='Focus  F9', command=self.toggle_focus).pack(side='right', padx=12, pady=(0, 8))
        mode = ttk.Combobox(tools, textvariable=self.reading_mode, values=['Pages', 'Continuous'], width=12, state='readonly')
        mode.pack(side='right', padx=8, pady=(0, 8))
        mode.bind('<<ComboboxSelected>>', self.change_reading_mode)
        self.format_notice = tk.Label(self.reading, text='', anchor='w', bg='#ede9dd', fg='#66614f',
                                      padx=14, pady=5, font=('Segoe UI', 9), cursor='hand2')
        self.format_notice.bind('<Button-1>', self.show_format_details)
        self.body = tk.Frame(self.reading, bg='#e7e3d9')
        self.body.pack(fill='both', expand=True)
        self.build_bookmarks_panel()
        area = tk.Frame(self.body)
        area.pack(side='left', fill='both', expand=True)
        self.canvas = tk.Canvas(area, bg='#e7e3d9', highlightthickness=0)
        scroll = ttk.Scrollbar(area, command=self.canvas.yview)
        scroll.pack(side='right', fill='y')
        horizontal = ttk.Scrollbar(area, orient='horizontal', command=self.canvas.xview)
        horizontal.pack(side='bottom', fill='x')
        self.canvas.pack(fill='both', expand=True)
        self.continuous = ContinuousPages(self)
        def scrolled(first, last):
            scroll.set(first, last)
            needed = self.reading_mode.get() == 'Continuous' or float(first) > 0 or float(last) < .999
            if needed and not scroll.winfo_manager():
                scroll.pack(side='right', fill='y', before=self.canvas)
            elif not needed and scroll.winfo_manager():
                scroll.pack_forget()
            if self.reading_mode.get() == 'Continuous':
                self.continuous.schedule()
        def horizontally_scrolled(first, last):
            horizontal.set(first, last)
            needed = float(first) > 0 or float(last) < .999
            if needed and not horizontal.winfo_manager():
                horizontal.pack(side='bottom', fill='x', before=self.canvas)
            elif not needed and horizontal.winfo_manager():
                horizontal.pack_forget()
        self.canvas.configure(yscrollcommand=scrolled, xscrollcommand=horizontally_scrolled)
        self.canvas.bind('<Configure>', self.schedule_render)
        self.canvas.bind('<Button-1>', self.page_click)
        self.reader_bottom = bottom = tk.Frame(self.reading, bg='#f4f2ec')
        bottom.pack(fill='x')
        self.prev_button = ttk.Button(bottom, text='← Previous', command=lambda: self.turn(-1))
        self.prev_button.pack(side='left', padx=12, pady=10)
        self.next_button = ttk.Button(bottom, text='Next →', command=lambda: self.turn(1))
        self.next_button.pack(side='right', padx=12, pady=10)
        self.page_label = ttk.Button(bottom, text='', command=self.go_to_page)
        self.page_label.pack(pady=(6, 0))
        self.reader_hint = tk.Label(bottom, text='Arrows: turn pages   ·   Ctrl+B: bookmark   ·   Ctrl+N: note   ·   F11: full screen', font=('Segoe UI', 8), fg='#74796c', bg='#f4f2ec')
        self.reader_hint.pack(pady=(0, 5))
        self.focus_exit = ttk.Button(self.reading, text='Exit focus  ·  Esc', command=self.toggle_focus)

    def build_bookmarks_panel(self):
        self.bookmarks_panel = tk.Frame(self.body, width=280, bg='#f7f5ef', padx=14, pady=16)
        self.bookmarks_panel.pack_propagate(False)
        if self.bookmarks_visible:
            self.bookmarks_panel.pack(side='right', fill='y')
        panel_head = tk.Frame(self.bookmarks_panel, bg='#f7f5ef')
        panel_head.pack(fill='x')
        tk.Label(panel_head, text='Saved places', font=('Georgia', 18),
                 bg='#f7f5ef', fg='#303b32').pack(side='left')
        tk.Button(panel_head, text='×', command=self.toggle_bookmarks_panel, relief='flat',
                  bg='#f7f5ef', fg='#636b5d', font=('Segoe UI', 15), cursor='hand2').pack(side='right')
        tk.Label(self.bookmarks_panel, text='FOR THIS FILE', font=('Segoe UI', 8, 'bold'),
                 bg='#f7f5ef', fg='#7b8173').pack(anchor='w', pady=(12, 3))
        self.bookmark_file_label = tk.Label(self.bookmarks_panel, text='', wraplength=245,
                                            justify='left', anchor='w', font=('Segoe UI', 9),
                                            bg='#f7f5ef', fg='#636b5d')
        self.bookmark_file_label.pack(fill='x', pady=(0, 12))
        tabs = tk.Frame(self.bookmarks_panel, bg='#f7f5ef')
        tabs.pack(fill='x', pady=(0, 8))
        self.marks_tab_button = ttk.Button(tabs, text='Bookmarks', command=lambda: self.select_saved_tab('Bookmarks'))
        self.marks_tab_button.pack(side='left', fill='x', expand=True)
        self.notes_tab_button = ttk.Button(tabs, text='Notes', command=lambda: self.select_saved_tab('Notes'))
        self.notes_tab_button.pack(side='left', fill='x', expand=True)
        self.save_place_button = ttk.Button(self.bookmarks_panel, text='+ Save this page', command=self.add_bookmark)
        self.save_place_button.pack(fill='x')
        tk.Label(self.bookmarks_panel, text='Click a link to return to that place.', font=('Segoe UI', 8),
                 bg='#f7f5ef', fg='#7b8173').pack(anchor='w', pady=(8, 12))
        area = tk.Frame(self.bookmarks_panel, bg='#f7f5ef')
        area.pack(fill='both', expand=True)
        self.marks_canvas = tk.Canvas(area, bg='#f7f5ef', highlightthickness=0)
        bar = ttk.Scrollbar(area, command=self.marks_canvas.yview)
        bar.pack(side='right', fill='y')
        self.marks_canvas.pack(fill='both', expand=True)
        self.marks_canvas.configure(yscrollcommand=bar.set)
        self.marks_list = tk.Frame(self.marks_canvas, bg='#f7f5ef')
        self.marks_window = self.marks_canvas.create_window(0, 0, window=self.marks_list, anchor='nw')
        self.marks_canvas.bind('<Configure>', lambda e: self.marks_canvas.itemconfigure(self.marks_window, width=e.width))
        self.marks_list.bind('<Configure>', lambda e: self.marks_canvas.configure(scrollregion=self.marks_canvas.bbox('all')))

    def toggle_bookmarks_panel(self):
        if self.focus_reading:
            self.toggle_focus()
        self.bookmarks_visible = not self.bookmarks_visible
        if self.bookmarks_visible:
            # Pack before the expanding page area so the sidebar always has its own width.
            self.bookmarks_panel.pack(side='right', fill='y', before=self.body.winfo_children()[-1])
        else:
            self.bookmarks_panel.pack_forget()
        self.store.data['bookmarks_visible'] = self.bookmarks_visible
        self.persist()

    def render_bookmarks(self):
        if not self.book:
            return
        marks = self.store.book(self.book.path).get('marks', [])
        notes = self.store.book(self.book.path).get('notes', [])
        self.bookmarks_button.configure(text=f'Saved places ({len(marks) + len(notes)})')
        self.marks_tab_button.configure(text=f'Bookmarks ({len(marks)})', style='Selected.TButton' if self.saved_tab == 'Bookmarks' else 'TButton')
        self.notes_tab_button.configure(text=f'Notes ({len(notes)})', style='Selected.TButton' if self.saved_tab == 'Notes' else 'TButton')
        self.save_place_button.configure(text='+ Note on this page' if self.saved_tab == 'Notes' else '+ Save this page',
                                        command=self.edit_note if self.saved_tab == 'Notes' else self.add_bookmark)
        self.bookmark_file_label.configure(text=self.book.path.name)
        fraction = self.marks_canvas.yview()[0]
        for child in self.marks_list.winfo_children():
            child.destroy()
        if self.saved_tab == 'Notes':
            self.render_notes(notes)
            self.marks_canvas.update_idletasks()
            self.marks_canvas.yview_moveto(fraction)
            self.apply_reader_colors()
            return
        if not marks:
            tk.Label(self.marks_list, text='No bookmarks in this file yet.\nSave a page and give it a name.',
                     wraplength=220, justify='left', font=('Segoe UI', 10),
                     bg='#f7f5ef', fg='#7b8173').pack(anchor='w', pady=20)
        for index, mark in enumerate(marks, 1):
            active = mark['page'] == self.book.page and mark.get('fontsize', 16) == self.book.fontsize
            bg = '#e5ecdf' if active else '#f7f5ef'
            card = tk.Frame(self.marks_list, bg=bg, padx=6, pady=8)
            card.pack(fill='x', pady=(0, 7))
            link = tk.Label(card, text=f"{index}. {mark['label']}", font=('Segoe UI', 11, 'underline'),
                            fg='#326650', bg=bg, cursor='hand2', wraplength=210, justify='left', anchor='w',
                            takefocus=True)
            link.pack(fill='x')
            link.bind('<Button-1>', lambda e, m=mark: self.jump_to_mark(m))
            link.bind('<Return>', lambda e, m=mark: self.jump_to_mark(m))
            link.bind('<space>', lambda e, m=mark: (self.jump_to_mark(m), 'break')[-1])
            place = f"Page {mark['page'] + 1}" + (' · You are here' if active else '')
            tk.Label(card, text=place, font=('Segoe UI', 8), fg='#7b8173', bg=bg).pack(anchor='w', pady=(4, 5))
            row = tk.Frame(card, bg=bg)
            row.pack(anchor='w')
            for text, action in [('Rename', self.rename_bookmark), ('Delete', self.delete_bookmark)]:
                button = tk.Button(row, text=text, command=lambda a=action, m=mark: a(m),
                                   relief='flat', bd=0, bg=bg, fg='#677063', activebackground=bg,
                                   font=('Segoe UI', 8), cursor='hand2', padx=4)
                button.pack(side='left', padx=(0, 10))
        self.marks_canvas.update_idletasks()
        self.marks_canvas.yview_moveto(fraction)
        self.apply_reader_colors()

    def show_format_details(self, event=None):
        if self.book and self.book.details:
            messagebox.showinfo('About this reading view', self.book.details, parent=self)

    def shelf_resize(self, event):
        self.shelf_canvas.itemconfigure(self.cards_id, width=event.width)
        columns = max(2, event.width // 230)
        for item, _ in self._visible_rows.values():
            self.shelf_canvas.itemconfigure(item, width=event.width)
        if columns != self.columns:
            self.columns = columns
            self.fill_shelf()

    def choose_folder(self):
        path = filedialog.askdirectory(title='Choose a folder — books appear after selection', parent=self,
                                       mustexist=True, initialdir=self.store.data.get('folder') or str(Path.home()))
        if path:
            self.store.data['folder'] = path
            self.shelf_view = 'Books'
            self.saved_file = None
            self.recursive.set(True)
            self.query.set('')
            self.category_filter.set('All categories')
            self.show_shelf()
            self.refresh()
            self.shelf_canvas.yview_moveto(0)

    def choose_file(self):
        path = filedialog.askopenfilename(title='Open a book or document', filetypes=[
            ('All readable files', ' '.join('*' + x for x in sorted(FORMATS))),
            ('PDF documents', '*.pdf'), ('Word and text documents', '*.docx *.doc *.odt *.rtf *.txt'),
            ('Ebooks', '*.epub *.azw3 *.azw *.mobi *.fb2 *.cbz'),
            ('Markdown and web pages', '*.md *.markdown *.html *.htm *.xhtml'),
            ('Images and scans', '*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.gif *.webp *.svg'),
            ('Presentations', '*.pptx *.ppt *.odp'), ('All files', '*.*')])
        if path:
            self.open_book(path)

    def refresh(self):
        self.store.path_keys.clear()
        folder = self.store.data.get('folder')
        self.store.data['recursive'] = self.recursive.get()
        self.save_store()
        if folder:
            try:
                self.paths = scan_folder(folder, self.recursive.get())
                self.folder_label.configure(text=Path(folder).name or folder)
            except (OSError, ValueError, KeyError) as error:
                self.paths = []
                self.folder_label.configure(text=f'Folder unavailable: {error}')
            else:
                # Optional titles/categories must never prevent listing readable files.
                try:
                    self.store.import_catalog(folder)
                except (OSError, ValueError, KeyError) as error:
                    self.folder_label.configure(text=f'{Path(folder).name or folder} · Could not load optional catalog')
        self.update_category_choices()
        self.save_store()
        self.fill_shelf()

    def update_category_choices(self):
        choices = ['All categories', 'Uncategorized'] + self.store.categories()
        self.category_select.configure(values=choices)
        if self.category_filter.get() not in choices:
            self.category_filter.set('All categories')

    def change_shelf_view(self, event=None):
        self.store.data.update(category_filter=self.category_filter.get(), sort_order=self.sort_order.get())
        self.save_store()
        self.shelf_canvas.yview_moveto(0)
        self.fill_shelf()

    def edit_category(self, path):
        dialog = tk.Toplevel(self)
        dialog.title('Set file category')
        dialog.geometry('440x235')
        dialog.transient(self)
        dialog.grab_set()
        tk.Label(dialog, text=library_title(path, self.store.book(path)), wraplength=390,
                 font=('Segoe UI', 11), justify='left').pack(anchor='w', padx=20, pady=(18, 12))
        tk.Label(dialog, text='Choose a category or type a new one.', font=('Segoe UI', 10)).pack(anchor='w', padx=20)
        value = tk.StringVar(value=library_category(self.store.book(path)))
        field = ttk.Combobox(dialog, textvariable=value, values=['Uncategorized'] + self.store.categories(), width=38)
        field.pack(padx=20, pady=10, fill='x')
        field.focus_set()
        def save(event=None):
            try:
                self.store.set_category(path, value.get())
            except (ValueError, OSError) as error:
                messagebox.showerror('Could not save category', str(error), parent=dialog)
                return
            dialog.destroy()
            self.update_category_choices()
            self.fill_shelf()
        buttons = tk.Frame(dialog)
        buttons.pack(fill='x', padx=20, pady=6)
        ttk.Button(buttons, text='Save', command=save).pack(side='right')
        ttk.Button(buttons, text='Cancel', command=dialog.destroy).pack(side='right', padx=8)
        dialog.bind('<Return>', save)

    def fill_shelf(self):
        if not hasattr(self, 'cards'):
            return
        if self.last_book_path():
            self.resume_button.pack(side='left', padx=8)
        else:
            self.resume_button.pack_forget()
        self._shelf_rows = []
        for item, frame in self._visible_rows.values():
            self.shelf_canvas.delete(item)
            frame.destroy()
        self._visible_rows.clear()
        self.shelf_canvas.itemconfigure(self.cards_id, state='normal')
        for child in self.cards.winfo_children():
            child.destroy()
        self.books_tab.configure(style='Selected.TButton' if self.shelf_view == 'Books' else 'TButton')
        self.saved_home_button.configure(style='Selected.TButton' if self.shelf_view == 'Saved places' else 'TButton')
        self.library_heading.configure(text='Your saved places' if self.shelf_view == 'Saved places' else 'Your bookshelf')
        if self.shelf_view == 'Saved places':
            self.fill_saved_places()
            self.after_idle(self._size_static_shelf)
            return
        query = self.query.get().casefold()
        paths = shelf_paths(self.paths, self.store, query, self.category_filter.get(), self.sort_order.get())
        self.library_count.configure(text=f'{len(paths)} of {len(self.paths)} files')
        columns = max(2, self.columns)
        for col in range(12):
            self.cards.columnconfigure(col, weight=1 if col < columns else 0, uniform='cards' if col < columns else '')
        if not paths:
            self.after_idle(self._size_static_shelf)
            has_folder = bool(self.store.data.get('folder'))
            text = 'No matching books' if query or self.category_filter.get() != 'All categories' else ('No books in this folder yet' if has_folder else 'A quieter way to read.')
            tk.Label(self.cards, text=text, bg='#f4f2ec', fg='#4e5947', font=('Georgia', 24)).grid(row=0, column=0, columnspan=columns, pady=(110, 12))
            hint = ('Choose a folder of books, or open a single file to begin.\nYour place is saved whenever you turn a page.' if not has_folder else
                    'Try clearing the search or choosing All categories.' if query or self.category_filter.get() != 'All categories' else
                    'No supported books found. Choose another folder or open a file directly.' if self.recursive.get() else
                    'Books inside subfolders are hidden. Turn on Subfolders above to include them.')
            tk.Label(self.cards, text=hint, bg='#f4f2ec', fg='#7b8075', font=('Segoe UI', 11), justify='center').grid(row=1, column=0, columnspan=columns, pady=12)
            return
        self.shelf_canvas.itemconfigure(self.cards_id, state='hidden')
        # Each row contains either a category heading or a tuple of book paths.
        grouped = self.sort_order.get() == 'Category'
        groups = groupby(paths, lambda p: library_category(self.store.book(p))) if grouped else [(None, paths)]
        rows, tops, top = [], [], 0
        point = self.winfo_fpixels('1p')
        for category, members in groups:
            books = list(members)
            if grouped:
                rows.append(f'{category}  ·  {len(books)}')
                tops.append(top)
                top += int(32 + 24 * point)
            for index in range(0, len(books), columns):
                row = tuple(books[index:index + columns])
                rows.append(row)
                tops.append(top)
                states = [self.store.book(path) for path in row]
                height = 295 + 26 * point
                if any(state.get('author') for state in states):
                    height += 12 + 12 * point
                if any(state.get('marks') or state.get('notes') for state in states):
                    height += 12 + 13 * point
                top += int(height)
        self._row_tops = tops
        self._shelf_rows = rows
        self.shelf_canvas.configure(scrollregion=(0, 0, self.shelf_canvas.winfo_width(), top))
        self.paint_shelf_rows()

    def _size_static_shelf(self):
        if not self._shelf_rows:
            self.shelf_canvas.configure(scrollregion=self.shelf_canvas.bbox(self.cards_id))

    def paint_shelf_rows(self):
        if not self._shelf_rows:
            return
        canvas = self.shelf_canvas
        y = canvas.canvasy(0)
        first = max(0, bisect_right(self._row_tops, y) - 2)
        stop = min(len(self._shelf_rows), bisect_right(self._row_tops, y + canvas.winfo_height()) + 1)
        for index in list(self._visible_rows):
            if not first <= index < stop:
                item, frame = self._visible_rows.pop(index)
                canvas.delete(item)
                frame.destroy()
        for index in range(first, stop):
            if index in self._visible_rows:
                continue
            frame = tk.Frame(canvas, bg='#f4f2ec')
            item = canvas.create_window(0, self._row_tops[index], width=max(1, canvas.winfo_width()),
                                        window=frame, anchor='nw')
            self._visible_rows[index] = item, frame
            row = self._shelf_rows[index]
            if isinstance(row, str):
                tk.Label(frame, text=row, font=('Georgia', 18), bg='#f4f2ec', fg='#465940').pack(anchor='w', padx=12, pady=(18, 0))
                continue
            for col in range(max(2, self.columns)):
                frame.columnconfigure(col, weight=1, uniform='books')
            for col, path in enumerate(row):
                self.draw_book_card(frame, col, path)

    def draw_book_card(self, frame, column, path):
        colors = ['#667760', '#927256', '#626e79', '#836969', '#787151']
        state = self.store.book(path)
        category = library_category(state)
        title = library_title(path, state)
        if len(title) > 135:
            title = title[:132] + '…'
        cell = tk.Frame(frame, bg='#f4f2ec', padx=12, pady=16)
        cell.grid(row=0, column=column, sticky='nsew')
        cover = tk.Frame(cell, bg=colors[int(book_key(path)[:2], 16) % len(colors)], width=175, height=212, cursor='hand2')
        cover.pack(fill='x')
        cover.pack_propagate(False)
        stripe = tk.Frame(cover, bg='#ffffff', width=2)
        stripe.pack(side='left', fill='y', padx=(8, 0), pady=10)
        tag = tk.Label(cover, text=path.suffix[1:].upper(), bg=cover['bg'], fg='#ece9df', font=('Segoe UI', 8, 'bold'))
        tag.pack(anchor='w', padx=16, pady=(18, 14))
        label = tk.Label(cover, text=title, wraplength=166, justify='left', anchor='nw', bg=cover['bg'], fg='#fffaf0', font=('Georgia', 13))
        label.pack(fill='both', expand=True, padx=16, pady=(0, 15))
        for widget in (cover, stripe, tag, label):
            widget.bind('<Button-1>', lambda e, p=path: self.open_book(p))
        author = state.get('author', '')
        if author:
            tk.Label(cell, text=author if len(author) < 39 else author[:36] + '…',
                     bg='#f4f2ec', fg='#787b72', font=('Segoe UI', 8)).pack(anchor='w', pady=(7, 0))
        category_button = tk.Button(cell, text=category + ' ▾', command=lambda p=path: self.edit_category(p),
                    bg='#f4f2ec', fg='#326650', activebackground='#e7e3d9', relief='flat',
                    cursor='hand2', font=('Segoe UI', 9), anchor='w', padx=0)
        category_button.pack(fill='x', pady=(4, 0))
        progress = f"Continue · page {state.get('page', 0) + 1}" if 'page' in state else 'Start reading'
        ttk.Button(cell, text=progress, command=lambda p=path: self.open_book(p)).pack(fill='x', pady=(9, 0))
        count = len(state.get('marks', [])) + len(state.get('notes', []))
        if count:
            tk.Button(cell, text=f'{count} saved place' + ('s' if count != 1 else '') + ' →',
                     command=lambda p=path: self.change_home_view('Saved places', p), relief='flat', bd=0,
                     cursor='hand2', bg='#f4f2ec', fg='#326650', font=('Segoe UI', 9, 'underline')).pack(anchor='w', pady=(6, 0))

    def show_shelf(self):
        if self.focus_reading:
            self.toggle_focus()
        if self.book:
            self.sync_position()
            self.persist()
        self.reading.pack_forget()
        self.shelf.pack(fill='both', expand=True)
        self.title('Quiet Reader — Your bookshelf')
        self.fill_shelf()

    def prepare_and_open(self, path):
        """Only conversion runs on this worker; MuPDF always stays on the UI thread."""
        if self._opening:
            return
        self._opening = True
        result = queue.Queue()
        cancelled = threading.Event()
        self._cancel_conversion = cancelled
        popup = tk.Toplevel(self)
        popup.title('Opening document')
        popup.geometry('410x155')
        popup.transient(self)
        popup.grab_set()
        label = tk.Label(popup, text='Preparing a local reading copy…', font=('Segoe UI', 11))
        label.pack(pady=(20, 12))
        progress = ttk.Progressbar(popup, mode='indeterminate', length=330)
        progress.pack()
        progress.start(15)

        def cancel():
            cancelled.set()
            label.configure(text='Cancelling…')
        popup.protocol('WM_DELETE_WINDOW', cancel)
        ttk.Button(popup, text='Cancel', command=cancel).pack(pady=12)

        def worker():
            try:
                result.put(prepare_file(path, self.store.directory / 'cache', cancelled))
            except Exception as error:
                result.put(error)

        def poll():
            try:
                prepared = result.get_nowait()
            except queue.Empty:
                self.after(60, poll)
                return
            self._opening = False
            progress.stop()
            popup.destroy()
            if cancelled.is_set():
                self._pending_place = None
                if getattr(self, '_closing', False):
                    self.shutdown()
                return
            if isinstance(prepared, Exception):
                self._pending_place = None
                messagebox.showerror('Could not open this document', str(prepared), parent=self)
            else:
                self.open_book(path, prepared)
        threading.Thread(target=worker, daemon=True).start()
        self.after(60, poll)

    def open_book(self, path, prepared=None):
        if self._opening:
            return
        self.sync_position()
        if Path(path).suffix.lower() in CONVERTED_FORMATS and prepared is None:
            self.prepare_and_open(path)
            return
        self.configure(cursor='watch')
        self.update_idletasks()
        candidate = None
        try:
            candidate = Book(path, self.store.directory / 'cache', prepared)
            if candidate.doc.needs_pass:
                password = simpledialog.askstring('Password required', 'Enter this PDF’s password:', show='*', parent=self)
                if not password or not candidate.doc.authenticate(password):
                    raise ValueError('The PDF was not unlocked.')
            state = self.store.book(path)
            candidate.layout(max(10, min(28, int(state.get('fontsize', 16)))))
            if not candidate.doc.page_count:
                raise ValueError('This book has no readable pages.')
            candidate.page = max(0, min(int(state.get('page', 0)), candidate.doc.page_count - 1))
            if self.book:
                self.persist()
                self.book.close()
            self.book = candidate
            self.book.title = state.get('display_title') or self.book.title
            state['last_opened'] = time.time()
            candidate = None
            self.continuous.clear()
            self._page_offset = float(state.get('page_offset', 0))
            self.zoom = 1.0
            self.shelf.pack_forget()
            self.reading.pack(fill='both', expand=True)
            title = self.book.title
            self.title_label.configure(text=title if len(title) < 65 else title[:62] + '…')
            self.title('Quiet Reader — ' + title)
            if self.book.note:
                hint = '  ·  Details' if self.book.details else ''
                self.format_notice.configure(text=self.book.note + hint)
                self.format_notice.pack(fill='x', before=self.body)
            else:
                self.format_notice.pack_forget()
            self.update_idletasks()
            self.render()
            if self._pending_place and Path(self._pending_place[0]).resolve() == self.book.path:
                _, mark, kind = self._pending_place
                self._pending_place = None
                self.jump_to_mark(mark)
                self.select_saved_tab('Notes' if kind == 'Note' else 'Bookmarks')
            self.canvas.focus_set()
        except Exception as error:
            self._pending_place = None
            if candidate:
                candidate.close()
            messagebox.showerror('Could not open this book', f'{error}\n\nTry a DRM-free PDF or EPUB if this format is unsupported.', parent=self)
        finally:
            self.configure(cursor='')

    def render(self):
        if not self.book or not self.reading.winfo_ismapped():
            return
        try:
            width, height = max(300, self.canvas.winfo_width()), max(300, self.canvas.winfo_height())
            bg, _, _ = PALETTES[self.theme.get()]
            self.canvas.configure(bg=bg)
            if self.reading_mode.get() == 'Continuous':
                self.continuous.show()
                self.update_reading_labels()
                self.render_bookmarks()
                self.persist()
                return
            self.continuous.clear()
            im = self.book.image(width - 64, height - 40, self.theme.get(), self.zoom, **self.appearance_options())
            self._photo = ImageTk.PhotoImage(im)
            self.canvas.delete('all')
            x, y = max(24, (width - im.width) // 2), 18
            self.canvas.create_rectangle(x + 4, y + 5, x + im.width + 4, y + im.height + 5, fill='#000000' if self.theme.get() == 'Night' else '#cbc6b9', outline='')
            self.canvas.create_image(x, y, image=self._photo, anchor='nw')
            self.canvas.configure(scrollregion=(0, 0, max(width, im.width + 48), max(height, im.height + 40)))
            self.canvas.yview_moveto(0)
            self.canvas.xview_moveto(0)
            self.update_reading_labels()
            self.render_bookmarks()
            self.persist()
        except Exception as error:
            messagebox.showerror('Page could not be displayed', str(error), parent=self)

    def schedule_render(self, event=None):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(120, self.delayed_render)

    def delayed_render(self):
        self._resize_job = None
        self.render()

    def key_turn(self, event, delta):
        if getattr(event, 'keysym', '') == 'space' and isinstance(event.widget, (tk.Button, ttk.Button)):
            return
        if event.widget.winfo_toplevel() == self and self.reading.winfo_ismapped() and not isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            self.turn(delta)
            return 'break'

    def turn(self, delta):
        if self.book:
            self.sync_position()
            self.book.page = max(0, min(self.book.doc.page_count - 1, self.book.page + delta))
            self._page_offset = 0
            self.render()

    def page_click(self, event):
        self.canvas.focus_set()
        if self.zoom == 1 and self.reading_mode.get() == 'Pages':
            if event.x > self.canvas.winfo_width() * .72:
                self.turn(1)
            elif event.x < self.canvas.winfo_width() * .28:
                self.turn(-1)

    def wheel(self, event):
        if event.widget.winfo_toplevel() != self:
            return
        steps = -int(event.delta / 120)
        if str(event.widget).startswith(str(self.bookmarks_panel)):
            self.marks_canvas.yview_scroll(steps, 'units')
            return
        if self.shelf.winfo_ismapped():
            self.shelf_canvas.yview_scroll(steps, 'units')
        elif self.reading_mode.get() == 'Continuous' or self.zoom > 1:
            total = max(1, float(self.canvas.cget('scrollregion').split()[3]))
            self.canvas.yview_moveto(self.canvas.yview()[0] + steps * 80 / total)
            self.continuous.schedule()

    def go_to_page(self):
        if not self.book:
            return
        page = simpledialog.askinteger('Go to page', f'Page (1–{self.book.doc.page_count})', initialvalue=self.book.page + 1, minvalue=1, maxvalue=self.book.doc.page_count, parent=self)
        if page is not None:
            self.book.page = page - 1
            self._page_offset = 0
            self.render()

    def change_size(self, delta):
        if not self.book:
            return
        self.sync_position()
        if self.book.doc.is_reflowable:
            self.book.layout(max(10, min(28, self.book.fontsize + delta)))
            self._page_offset = 0
        else:
            self.zoom = max(1, min(3, round(self.zoom + delta * .2, 1)))
        self.render()

    def current_mark(self):
        if not self.book:
            return None
        return next((m for m in self.store.book(self.book.path).get('marks', [])
                     if m['page'] == self.book.page and m.get('fontsize', 16) == self.book.fontsize), None)

    def add_bookmark(self, label=None):
        if not self.book or not self.reading.winfo_ismapped():
            return
        self.sync_position()
        if self.focus_reading:
            self.toggle_focus()
        self.saved_tab = 'Bookmarks'
        marks = self.store.book(self.book.path).setdefault('marks', [])
        text = ' '.join(self.book.doc[self.book.page].get_text().split())[:65]
        if label is None:
            label = simpledialog.askstring('Name this bookmark',
                f'Save a link to page {self.book.page + 1} in this file:',
                initialvalue=text or f'Page {self.book.page + 1}', parent=self)
        if label is None:
            return
        label = label.strip()[:200] or f'Page {self.book.page + 1}'
        mark = {'id': uuid.uuid4().hex, 'page': self.book.page,
                'fontsize': self.book.fontsize, 'label': label, 'page_offset': self._page_offset}
        marks.append(mark)
        if not self.bookmarks_visible:
            self.toggle_bookmarks_panel()
        self.render()
        self.marks_canvas.yview_moveto(1)
        return mark

    def rename_bookmark(self, mark, label=None):
        if label is None:
            label = simpledialog.askstring('Rename bookmark', 'Bookmark name:', initialvalue=mark['label'], parent=self)
        if label is not None and label.strip():
            mark['label'] = label.strip()[:200]
            self.render()

    def delete_bookmark(self, mark):
        marks = self.store.book(self.book.path).get('marks', [])
        if mark in marks:
            marks.remove(mark)
            self.render()

    def jump_to_mark(self, mark):
        self.book.layout(mark.get('fontsize', 16))
        self.book.page = max(0, min(mark['page'], self.book.doc.page_count - 1))
        self._page_offset = float(mark.get('page_offset', 0))
        self.render()
        self.canvas.focus_set()

    def navigation(self):
        if not self.book:
            return
        dialog = tk.Toplevel(self)
        dialog.title('Table of contents')
        dialog.geometry('620x530')
        dialog.transient(self)
        dialog.grab_set()
        tabs = ttk.Notebook(dialog)
        tabs.pack(fill='both', expand=True, padx=12, pady=12)
        for name in ('Contents',):
            frame = ttk.Frame(tabs)
            tabs.add(frame, text=name)
            listing = tk.Listbox(frame, font=('Segoe UI', 11), relief='flat', activestyle='dotbox', exportselection=False)
            bar = ttk.Scrollbar(frame, command=listing.yview)
            bar.pack(side='right', fill='y')
            listing.pack(fill='both', expand=True)
            listing.configure(yscrollcommand=bar.set)
            entries = []
            for level, title, page in self.book.doc.get_toc():
                if page > 0:
                    listing.insert('end', '  ' * (min(level, 5) - 1) + title)
                    entries.append({'page': page - 1, 'fontsize': self.book.fontsize})
            if not entries:
                listing.insert('end', 'This file has no table of contents.')

            def jump(event=None, widget=listing, values=entries):
                selected = widget.curselection()
                if selected and values:
                    mark = values[selected[0]]
                    self.book.layout(mark.get('fontsize', 16))
                    self.book.page = min(max(0, mark['page']), self.book.doc.page_count - 1)
                    self._page_offset = 0
                    dialog.destroy()
                    self.render()
                    self.canvas.focus_set()
            listing.bind('<Double-Button-1>', jump)
            listing.bind('<Return>', jump)
            ttk.Button(frame, text='Go to selected', command=jump).pack(pady=8)
        tk.Label(dialog, text='Double-click an entry to jump to that section.', font=('Segoe UI', 9)).pack(pady=(0, 12))

    def persist(self):
        if self.book:
            state = self.store.book(self.book.path)
            state.update(page=self.book.page, page_offset=self._page_offset, fontsize=self.book.fontsize, title=self.book.title, path=str(self.book.path))
        self.store.data['theme'] = self.theme.get()
        self.store.data.update(paper_warmth=round(self.warmth.get()), paper_texture=self.texture.get(), keep_colors=self.keep_colors.get())
        self.save_store()

    def save_store(self):
        try:
            self.store.save()
        except OSError as error:
            if not getattr(self, '_save_error', False):
                self._save_error = True
                messagebox.showwarning('Reading position could not be saved', f'{error}\n\nKeep Quiet Reader in a writable folder.', parent=self)

    def fullscreen(self, event=None):
        self._full = not self._full
        self.attributes('-fullscreen', self._full)

    def escape(self, event=None):
        if event and event.widget.winfo_toplevel() != self:
            return
        if self.focus_reading:
            self.toggle_focus()
        elif self._full:
            self.fullscreen()
        elif self.reading.winfo_ismapped():
            self.show_shelf()

    def shutdown(self):
        editor = getattr(self, '_note_editor', None)
        if editor and editor.winfo_exists():
            self._close_note_editor()
            if editor.winfo_exists():
                return
        if self._opening:
            self._closing = True
            self._cancel_conversion.set()
            return
        self.sync_position()
        for job in self.tk.call('after', 'info'):
            self.after_cancel(job)
        self.persist()
        if self.book:
            self.book.close()
        self.update_idletasks()
        self.destroy()


def main():
    # Windows GUI executables have no console; libraries still expect writable streams.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')
    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    release_mutex = hold_install_mutex(BASE)
    try:
        directory = Path(os.environ.get('QUIET_READER_DATA', BASE / 'data')).resolve()
        path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 and Path(sys.argv[1]).is_file() else None
        with profile_session(directory, path) as session:
            if session is None:
                return
            app = Reader(directory)
            session.attach(app)
            if path:
                app.after(150, lambda: app.open_book(path))
            app.mainloop()
    finally:
        release_mutex()


if __name__ == '__main__':
    main()

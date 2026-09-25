"""Saved places and per-file notes. No document contents are changed."""
from pathlib import Path
import os
import tkinter as tk
from tkinter import ttk, messagebox
import uuid


def saved_places(store, paths=(), query='', category='All categories', only_file=None, sort='Title'):
    """Include opened single files as well as the shelf; skip missing files."""
    known = {str(Path(p).resolve()).casefold(): Path(p).resolve() for p in paths}
    for state in store.data['books'].values():
        if isinstance(state, dict) and state.get('path'):
            path = Path(state['path'])
            known.setdefault(str(path.resolve()).casefold(), path)
    entries = []
    for path in known.values():
        state = store.book(path)
        if not (state.get('marks') or state.get('notes')) or not path.is_file():
            continue
        if only_file and path.resolve() != Path(only_file).resolve():
            continue
        title = state.get('display_title') or state.get('title') or path.stem
        group = state.get('category') or 'Uncategorized'
        if category != 'All categories' and group != category:
            continue
        for kind, field in [('Bookmark', 'marks'), ('Note', 'notes')]:
            for mark in state.get(field, []):
                searchable = ' '.join((title, group, state.get('author', ''), mark.get('label', ''), mark.get('text', '')))
                if query.casefold() in searchable.casefold():
                    entries.append((path, title, group, kind, mark))
    def key(entry):
        path, title, group, kind, mark = entry
        prefix = {'Category': group, 'Author': store.book(path).get('author', ''), 'File type': path.suffix}.get(sort, title)
        return (prefix.casefold(), title.casefold(), str(path).casefold(), mark.get('page', 0), kind, mark.get('label', ''))
    return sorted(entries, key=key)


class SavedPlacesMixin:
    def last_book_path(self):
        states = sorted((s for s in self.store.data['books'].values() if isinstance(s, dict) and s.get('path') and s.get('last_opened')),
                        key=lambda s: s['last_opened'], reverse=True)
        return next((Path(s['path']) for s in states if Path(s['path']).is_file()), None)

    def resume_last_book(self):
        path = self.last_book_path()
        if path:
            self.open_book(path)

    def update_reading_labels(self):
        page, count = self.book.page + 1, self.book.doc.page_count
        self.page_label.configure(text=f'{page} / {count}    ·    {round(100 * page / count)}%')
        self.prev_button.configure(state='normal' if page > 1 else 'disabled')
        self.next_button.configure(state='normal' if page < count else 'disabled')
        self.size_label.configure(text=f'Text size {self.book.fontsize}' if self.book.doc.is_reflowable else f'Zoom {round(self.zoom * 100)}%')
        self.mark_button.configure(text='Bookmarked · +' if self.current_mark() else '+ Bookmark')

    def schedule_position_save(self):
        if self._position_job:
            self.after_cancel(self._position_job)
        def save():
            self._position_job = None
            self.persist()
        self._position_job = self.after(400, save)

    def sync_position(self):
        if self.reading_mode.get() == 'Continuous' and self.reading.winfo_ismapped():
            if self.continuous.job:
                self.after_cancel(self.continuous.job)
                self.continuous.job = None
            self.continuous.paint()

    def change_reading_mode(self, event=None):
        self._page_offset = 0
        self.store.data['reading_mode'] = self.reading_mode.get()
        self.continuous.clear()
        self.render()

    def select_saved_tab(self, name):
        if self.focus_reading:
            self.toggle_focus()
        self.saved_tab = name
        if not self.bookmarks_visible:
            self.toggle_bookmarks_panel()
        self.render_bookmarks()
        self.marks_canvas.yview_moveto(0)

    def change_home_view(self, name, path=None):
        self.shelf_view = name
        self.saved_file = path
        self.query.set('')
        self.category_filter.set('All categories')
        self.shelf_canvas.yview_moveto(0)
        self.fill_shelf()

    def fill_saved_places(self):
        entries = saved_places(self.store, self.paths, self.query.get(), self.category_filter.get(), self.saved_file, self.sort_order.get())
        self.library_count.configure(text=f'{len(entries)} saved places')
        for col in range(12):
            self.cards.columnconfigure(col, weight=1 if col == 0 else 0, uniform='')
        row = 0
        if self.saved_file:
            ttk.Button(self.cards, text='← All saved places', command=lambda: self.change_home_view('Saved places')).grid(row=row, column=0, sticky='w', padx=12, pady=10)
            row += 1
        if not entries:
            tk.Label(self.cards, text='Your places to return to', font=('Georgia', 24), bg='#f4f2ec', fg='#465940').grid(row=row, column=0, pady=(65, 12))
            tk.Label(self.cards, text='Save a bookmark or a note while reading.\nYou can find and open them here, across all your books.\nSearch and category filters apply; missing files are hidden.',
                     font=('Segoe UI', 10), bg='#f4f2ec', fg='#787b72').grid(row=row + 1, column=0, pady=10)
        previous = None
        for path, title, category, kind, mark in entries:
            if path != previous:
                heading = tk.Frame(self.cards, bg='#f4f2ec')
                heading.grid(row=row, column=0, sticky='ew', padx=12, pady=(18, 6))
                tk.Label(heading, text=title, font=('Georgia', 16), bg='#f4f2ec', fg='#354832', anchor='w',
                         wraplength=max(500, self.shelf_canvas.winfo_width() - 80), justify='left').pack(fill='x')
                tk.Label(heading, text=f'{category}  ·  {path.suffix[1:].upper()}', font=('Segoe UI', 9), bg='#f4f2ec', fg='#787b72').pack(anchor='w', pady=(3, 0))
                previous = path
                row += 1
            card = tk.Frame(self.cards, bg='#fbfaf6', padx=16, pady=12)
            card.grid(row=row, column=0, sticky='ew', padx=12, pady=4)
            link = tk.Button(card, text=mark.get('label') or f'Page {mark["page"] + 1}', anchor='w', justify='left',
                             wraplength=max(450, self.shelf_canvas.winfo_width() - 100), font=('Segoe UI', 11, 'underline'),
                             bg='#fbfaf6', fg='#326650', activebackground='#edf0e6', relief='flat', bd=0, cursor='hand2',
                             command=lambda p=path, m=mark, k=kind: self.open_saved_place(p, m, k))
            link.pack(fill='x')
            tk.Label(card, text=f'{kind}  ·  Page {mark["page"] + 1}', font=('Segoe UI', 9), bg='#fbfaf6', fg='#787b72').pack(anchor='w', pady=(5, 0))
            if kind == 'Note':
                text = mark.get('text', '')
                tk.Label(card, text=text[:240] + ('…' if len(text) > 240 else ''), font=('Segoe UI', 10), bg='#fbfaf6', fg='#50594b',
                         wraplength=max(450, self.shelf_canvas.winfo_width() - 100), justify='left', anchor='w').pack(fill='x', pady=(7, 0))
            row += 1

    def open_saved_place(self, path, mark, kind):
        self._pending_place = (path, mark, kind)
        self.open_book(path)

    def home_links(self):
        from reader import BASE, VERSION
        popup = tk.Toplevel(self)
        popup.title('Help & files')
        popup.geometry('440x380')
        popup.configure(bg='#f4f2ec')
        popup.transient(self)
        tk.Label(popup, text=f'Quiet Reader {VERSION}', bg='#f4f2ec', fg='#354832', font=('Georgia', 20)).pack(anchor='w', padx=24, pady=(24, 16))
        folder = self.store.data.get('folder')
        guide = BASE / 'Quick Start.html'
        paths = [('Books folder', Path(folder) if folder else None), ('Reading data & backups', self.store.directory),
                 ('User guide', guide if guide.is_file() else BASE / 'README.md')]
        if folder:
            # Organization files are optional companions, never required by a public copy.
            parent = Path(folder).parent
            paths += [('Library review folder', parent / 'library-review'), ('Library organization report', parent / 'Library organization.md')]
        for label, path in paths:
            if path and path.exists():
                ttk.Button(popup, text=label + ' ↗', command=lambda p=path: self.open_local_file(p)).pack(fill='x', padx=24, pady=4)
        tk.Label(popup, text='Books and reading data stay on your computer.', bg='#f4f2ec', fg='#787b72', font=('Segoe UI', 9)).pack(anchor='w', padx=24, pady=18)

    def open_local_file(self, path):
        try:
            os.startfile(str(path))
        except OSError as error:
            messagebox.showerror('Could not open this location', str(error), parent=self)

    def render_notes(self, notes):
        if not notes:
            tk.Label(self.marks_list, text='Keep a thought with its page.\nYour notes belong only to this file.', wraplength=220,
                     justify='left', font=('Segoe UI', 10), bg='#f7f5ef', fg='#7b8173').pack(anchor='w', pady=20)
        for note in notes:
            active = note['page'] == self.book.page and note.get('fontsize', 16) == self.book.fontsize
            bg = '#e5ecdf' if active else '#f7f5ef'
            card = tk.Frame(self.marks_list, bg=bg, padx=6, pady=10)
            card.pack(fill='x', pady=(0, 7))
            tk.Label(card, text=note['label'], font=('Segoe UI', 11, 'bold'), bg=bg, fg='#354832',
                     wraplength=210, anchor='w', justify='left').pack(fill='x')
            tk.Button(card, text=f'Page {note["page"] + 1} →', font=('Segoe UI', 9, 'underline'), relief='flat', bd=0,
                      bg=bg, fg='#326650', cursor='hand2', command=lambda n=note: self.jump_to_mark(n)).pack(anchor='w', pady=4)
            text = note.get('text', '')
            tk.Label(card, text=text[:400] + ('…' if len(text) > 400 else ''), font=('Segoe UI', 10), bg=bg, fg='#50594b',
                     wraplength=210, justify='left', anchor='w').pack(fill='x')
            row = tk.Frame(card, bg=bg)
            row.pack(fill='x', pady=(7, 0))
            for label, action in [('Read / edit', self.edit_note), ('Delete', self.delete_note)]:
                tk.Button(row, text=label, font=('Segoe UI', 8), bg=bg, fg='#677063', relief='flat', bd=0, cursor='hand2',
                          command=lambda n=note, a=action: a(n)).pack(side='left', padx=(0, 12))
        deleted = getattr(self, '_deleted_note', None)
        if deleted and deleted[0] == self.book.path:
            ttk.Button(self.marks_list, text='Undo deleted note', command=self.undo_deleted_note).pack(fill='x', pady=10)

    def edit_note(self, note=None):
        if not self.book or not self.reading.winfo_ismapped() or self.grab_current():
            return
        self.sync_position()
        path = self.book.path
        location = dict(note) if note else {'id': uuid.uuid4().hex, 'page': self.book.page,
                                          'fontsize': self.book.fontsize, 'page_offset': self._page_offset}
        popup = tk.Toplevel(self)
        popup.title('Edit note' if note else 'Note on this page')
        popup.geometry('540x480')
        popup.minsize(430, 340)
        popup.configure(bg='#f4f2ec')
        popup.transient(self)
        popup.grab_set()
        tk.Label(popup, text=f'Page {location["page"] + 1} · {self.book.title}', font=('Segoe UI', 10), bg='#f4f2ec',
                 fg='#63745b', wraplength=480, justify='left').pack(anchor='w', padx=22, pady=(20, 12))
        title = tk.StringVar(value=location.get('label', ''))
        tk.Label(popup, text='Title (optional)', bg='#f4f2ec', fg='#50594b').pack(anchor='w', padx=22)
        ttk.Entry(popup, textvariable=title).pack(fill='x', padx=22, pady=(4, 12))
        area = tk.Frame(popup, bg='#f4f2ec')
        area.pack(fill='both', expand=True, padx=22)
        editor = tk.Text(area, wrap='word', undo=True, font=('Segoe UI', 11), bg='#fffdf8', fg='#303b32',
                         relief='flat', padx=12, pady=12, height=10)
        scroll = ttk.Scrollbar(area, command=editor.yview)
        scroll.pack(side='right', fill='y')
        editor.pack(fill='both', expand=True)
        editor.configure(yscrollcommand=scroll.set)
        editor.insert('1.0', location.get('text', ''))
        editor.focus_set()
        def close(event=None):
            changed = title.get() != location.get('label', '') or editor.get('1.0', 'end-1c') != location.get('text', '')
            if changed and not messagebox.askyesno('Discard unsaved note?', 'Discard the changes to this note?', parent=popup):
                return 'break'
            popup.destroy()
            return 'break'
        def save(event=None):
            content = editor.get('1.0', 'end-1c').strip()
            if not content:
                editor.focus_set()
                return 'break'
            self.save_note(path, location, title.get(), content, note)
            popup.destroy()
            self.select_saved_tab('Notes')
            return 'break'
        buttons = tk.Frame(popup, bg='#f4f2ec')
        buttons.pack(fill='x', padx=22, pady=16)
        ttk.Button(buttons, text='Save note', command=save).pack(side='right')
        ttk.Button(buttons, text='Cancel', command=close).pack(side='right', padx=8)
        popup.protocol('WM_DELETE_WINDOW', close)
        self._note_editor = popup
        self._close_note_editor = close
        popup.bind('<Escape>', close)
        popup.bind('<Control-Return>', save)

    def save_note(self, path, location, title, content, original=None):
        note = original if original is not None else dict(location)
        note.update(label=title.strip()[:200] or ' '.join(content.split())[:70], text=content)
        state = self.store.book(path)
        state['path'] = str(Path(path).resolve())
        if original is None:
            state.setdefault('notes', []).append(note)
        self.save_store()
        return note

    def delete_note(self, note):
        notes = self.store.book(self.book.path).get('notes', [])
        if note in notes:
            self._deleted_note = (self.book.path, notes.index(note), note)
            notes.remove(note)
            self.save_store()
            self.render_bookmarks()

    def undo_deleted_note(self):
        path, index, note = self._deleted_note
        self.store.book(path).setdefault('notes', []).insert(index, note)
        self._deleted_note = None
        self.save_store()
        self.render_bookmarks()

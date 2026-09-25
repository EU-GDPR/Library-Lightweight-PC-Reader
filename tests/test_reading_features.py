"""Continuous reading and saved-place integration, using disposable books/data."""
import json
from pathlib import Path
import tempfile
import tkinter as tk
import time
from types import SimpleNamespace
import unittest

import pymupdf as fitz
from reader import Reader, Store
from reader_saved import saved_places
from tests.test_reader import make_epub, make_docx


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'Long book.pdf'
        with fitz.open() as doc:
            for index in range(150):
                page = doc.new_page(width=420 if index % 2 else 600, height=700 if index % 2 else 800)
                page.insert_text((50, 70), f'Page {index + 1}: reading for a while.')
            doc.save(self.pdf)
        self.epub = self.root / 'Reflowable.epub'
        make_epub(self.epub)
        self.app = Reader(self.root / 'state')
        self.errors = []
        self.app.report_callback_exception = lambda *error: self.errors.append(error)
        self.app.update()

    def tearDown(self):
        self.app.shutdown()
        self.temp.cleanup()
        self.assertEqual(self.errors, [])

    def settle(self):
        deadline = time.monotonic() + .22
        while time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)

    def continuous(self, path=None):
        self.app.open_book(path or self.pdf)
        self.app.reading_mode.set('Continuous')
        self.app.change_reading_mode()
        self.settle()

    def test_scrolling_crosses_pages_with_bounded_images_and_restores_offset(self):
        self.continuous()
        app = self.app
        view = app.continuous
        target = (view.tops[73] - 18 + .35 * view.sizes[73][1]) / view.total
        app.canvas.yview_moveto(target)
        self.settle()
        self.assertEqual(app.book.page, 73)
        self.assertAlmostEqual(app._page_offset, .35, delta=.01)
        self.assertLessEqual(len(view.photos), 6)
        mark = app.add_bookmark('The exact spot')
        self.assertAlmostEqual(mark['page_offset'], .35, delta=.01)
        app.turn(25)
        self.settle()
        self.assertEqual(app.book.page, 98)
        self.assertLessEqual(len(view.photos), 6)
        app.jump_to_mark(mark)
        self.settle()
        self.assertEqual(app.book.page, 73)
        self.assertAlmostEqual(app._page_offset, .35, delta=.01)
        app.show_shelf()
        app.open_book(self.pdf)
        self.settle()
        self.assertEqual(app.book.page, 73)
        self.assertAlmostEqual(app._page_offset, .35, delta=.01)
        app.persist()
        restored = Store(app.store.directory)
        self.assertEqual(restored.data['reading_mode'], 'Continuous')
        self.assertEqual(restored.book(self.pdf)['page'], 73)
        self.assertAlmostEqual(restored.book(self.pdf)['page_offset'], .35, delta=.01)

    def test_mode_resize_theme_sidebar_and_last_page_keep_location(self):
        self.continuous()
        app = self.app
        app.turn(149)
        self.settle()
        self.assertEqual(app.book.page, 149)
        self.assertEqual(str(app.next_button['state']), 'disabled')
        app.toggle_bookmarks_panel()
        app.geometry('1020x700')
        self.settle()
        self.assertEqual(app.book.page, 149)
        app.theme.set('Night')
        app.render()
        self.settle()
        self.assertEqual(app.book.page, 149)
        app.reading_mode.set('Pages')
        app.change_reading_mode()
        self.settle()
        self.assertEqual(app.book.page, 149)
        self.assertFalse(app.continuous.photos)
        app.turn(-149)
        app.reading_mode.set('Continuous')
        app.change_reading_mode()
        self.settle()
        self.assertEqual(app.book.page, 0)

    def test_reflow_note_restores_original_font_and_page(self):
        self.continuous(self.epub)
        app = self.app
        app.turn(7)
        note = app.save_note(app.book.path, {'id': 'sample', 'page': 7, 'fontsize': 16, 'page_offset': .2}, 'A thought', 'This belongs to the seventh page.')
        app.change_size(4)
        self.settle()
        self.assertEqual(app.book.fontsize, 20)
        app.open_saved_place(self.epub, note, 'Note')
        self.settle()
        self.assertEqual(app.book.fontsize, 16)
        self.assertEqual(app.book.page, 7)
        self.assertAlmostEqual(app._page_offset, .2, delta=.01)
        self.assertEqual(app.saved_tab, 'Notes')

    def test_note_editing_is_per_file_and_delete_is_undoable(self):
        app = self.app
        app.open_book(self.pdf)
        note = app.save_note(self.pdf, {'id': 'unique', 'page': 2, 'fontsize': 16}, 'Title', 'Original text')
        app.save_note(self.pdf, note, 'Revised', 'Updated text', note)
        self.assertEqual(len(app.store.book(self.pdf)['notes']), 1)
        app.open_book(self.epub)
        self.assertEqual(app.store.book(self.epub).get('notes', []), [])
        app.open_book(self.pdf)
        app.select_saved_tab('Notes')
        app.delete_note(note)
        self.assertEqual(app.store.book(self.pdf)['notes'], [])
        app.undo_deleted_note()
        restored = Store(app.store.directory).book(self.pdf)['notes'][0]
        self.assertEqual(restored['label'], 'Revised')
        self.assertEqual(restored['text'], 'Updated text')
        self.assertEqual(restored['page'], 2)

    def test_saved_places_search_filter_and_front_page_links(self):
        app = self.app
        app.open_book(self.pdf)
        app.turn(2)
        mark = app.add_bookmark('A bookmark')
        app.store.set_category(self.pdf, 'Economics')
        app.save_note(self.pdf, {'id': 'unique', 'page': 4, 'fontsize': 16}, 'A note', 'Searchable special passage')
        app.open_book(self.epub)
        app.add_bookmark('An ebook bookmark')
        all_places = saved_places(app.store)
        self.assertEqual(len(all_places), 3)
        self.assertEqual(len(saved_places(app.store, category='Economics')), 2)
        self.assertEqual(len(saved_places(app.store, query='special')), 1)
        app.show_shelf()
        app.change_home_view('Saved places')
        self.assertEqual(app.library_count['text'], '3 saved places')
        app.open_saved_place(self.pdf, mark, 'Bookmark')
        self.assertEqual(app.book.page, 2)
        self.assertEqual(app.book.path, self.pdf)
        self.assertEqual(app.saved_tab, 'Bookmarks')

    def test_converted_document_saved_link_waits_for_conversion(self):
        app = self.app
        path = self.root / 'Document.docx'
        make_docx(path)
        note = app.save_note(path, {'id': 'docx', 'page': 2, 'fontsize': 18}, 'Word note', 'Linked to a converted document.')
        app.open_saved_place(path, note, 'Note')
        deadline = time.monotonic() + 8
        while app._opening and time.monotonic() < deadline:
            app.update()
            time.sleep(.02)
        self.assertEqual(app.book.path, path)
        self.assertEqual(app.book.page, 2)
        self.assertEqual(app.book.fontsize, 18)
        self.assertEqual(app.saved_tab, 'Notes')
        self.assertIsNone(app._pending_place)

    def test_arrows_do_not_navigate_while_typing_note(self):
        app = self.app
        app.open_book(self.pdf)
        self.assertEqual(app.key_turn(SimpleNamespace(widget=app.canvas, keysym='Down'), 1), 'break')
        self.assertEqual(app.book.page, 1)
        app.edit_note()
        popup = app.grab_current()
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        editor = next(w for w in descendants(popup) if isinstance(w, tk.Text))
        editor.insert('1.0', 'My thought\nA second line')
        app.key_turn(SimpleNamespace(widget=editor, keysym='Up'), -1)
        self.assertEqual(app.book.page, 1)
        save = next(w for w in descendants(popup) if w.winfo_class() == 'TButton' and w.cget('text') == 'Save note')
        save.invoke()
        self.settle()
        note = app.store.book(self.pdf)['notes'][0]
        self.assertEqual(note['page'], 1)
        self.assertEqual(note['text'], 'My thought\nA second line')
        app.toggle_bookmarks_panel()
        self.settle()
        self.assertFalse(app.bookmarks_panel.winfo_ismapped())
        app.select_saved_tab('Notes')
        self.settle()
        self.assertTrue(app.bookmarks_panel.winfo_ismapped())


if __name__ == '__main__':
    unittest.main()

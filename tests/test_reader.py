"""Integration checks for reading, reflow, persistence and native UI actions."""
import os
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import pymupdf as fitz
from PIL import Image
from reader import Book, Reader, Store, scan_folder, shelf_paths, library_title
from reader_formats import prepare_file, find_libreoffice


def make_epub(path):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        z.writestr('META-INF/container.xml', '''<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''')
        z.writestr('book.opf', '''<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test Book</dc:title><dc:identifier id="id">test</dc:identifier><dc:language>en</dc:language></metadata><manifest><item id="text" href="text.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="text"/></spine></package>''')
        z.writestr('text.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>A quiet test</h1>' + ''.join(f'<p>Paragraph {i}. A good book has a place to return to. ' + 'This is readable sample text. ' * 30 + '</p>' for i in range(80)) + '</body></html>')


def make_docx(path):
    """Small OOXML parser fixture with headings, a table, and a hyperlink."""
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>''')
        z.writestr('_rels/.rels', '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>''')
        z.writestr('word/styles.xml', '''<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style></w:styles>''')
        z.writestr('word/_rels/document.xml.rels', '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/><Relationship Id="link" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.com" TargetMode="External"/><Relationship Id="image" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image.png"/></Relationships>''')
        data = io.BytesIO()
        Image.new('RGB', (180, 50), '#558877').save(data, format='PNG')
        z.writestr('word/media/image.png', data.getvalue())
        body = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Reading a Word document</w:t></w:r></w:p>'
        body += '<w:p><w:r><w:t>A simple test of headings, paragraphs and tables.</w:t></w:r></w:p>'
        body += '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Chapter</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Notes</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        body += '<w:p><w:hyperlink r:id="link"><w:r><w:t>Reference link text</w:t></w:r></w:hyperlink></w:p>'
        body += '''<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><wp:extent cx="1714500" cy="476250"/><wp:docPr id="1" name="image"/><a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:blipFill><a:blip r:embed="image"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'''
        body += ''.join(f'<w:p><w:r><w:t>Paragraph {i}. ' + 'Take your time and enjoy reading. ' * 18 + '</w:t></w:r></w:p>' for i in range(24))
        z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>' + body + '</w:body></w:document>')


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'sample.pdf'
        d = fitz.open()
        for i in range(3):
            d.new_page().insert_text((72, 72), f'Test page {i + 1}')
        d.save(self.pdf)
        d.close()
        self.epub = self.root / 'sample.epub'
        make_epub(self.epub)

    def tearDown(self):
        self.temp.cleanup()

    def test_large_shelf_scroll_and_search_reach_last_book(self):
        app = Reader(self.root / 'shelf-state')
        try:
            app.update()
            app.paths = [self.root / f'Volume {i:03}.pdf' for i in range(250)]
            app.fill_shelf()
            app.update()
            self.assertLess(len(app._visible_rows), 10)
            app.shelf_canvas.yview_moveto(1)
            app.update()
            last = len(app._shelf_rows) - 1
            self.assertIn(last, app._visible_rows)
            self.assertIn(app.paths[-1], app._shelf_rows[last])
            self.assertLess(len(app._visible_rows), 10)
            app.query.set('Volume 249')
            app.update()
            self.assertEqual(app.library_count['text'], '1 of 250 files')
            self.assertIn(1, app._visible_rows)
            app.change_home_view('Saved places')
            app.update()
            self.assertFalse(app._visible_rows)
        finally:
            app.shutdown()

    def test_scan_and_recursive(self):
        sub = self.root / 'nested'
        sub.mkdir()
        (sub / 'book.TXT').write_text('Book')
        (self.root / 'ignore.exe').write_text('not a book')
        self.assertEqual(len(scan_folder(self.root)), 2)
        self.assertEqual(len(scan_folder(self.root, True)), 3)

    def test_choose_folder_shows_books_and_includes_subfolders(self):
        nested = self.root / 'nested'
        nested.mkdir()
        (nested / 'Another book.PDF').write_bytes(self.pdf.read_bytes())
        app = Reader(self.root / 'folder-state')
        try:
            app.update()
            app.change_home_view('Saved places', self.pdf)
            app.query.set('no match')
            app.category_filter.set('Politics')
            app.recursive.set(False)
            with patch('reader.filedialog.askdirectory', return_value=str(self.root)):
                app.choose_folder()
            app.update()
            self.assertEqual(app.shelf_view, 'Books')
            self.assertIsNone(app.saved_file)
            self.assertEqual(app.query.get(), '')
            self.assertEqual(app.category_filter.get(), 'All categories')
            self.assertEqual(app.library_count['text'], '3 of 3 files')
            self.assertEqual(len(app.paths), 3)
            app.recursive.set(False)
            app.refresh()
            self.assertEqual(app.library_count['text'], '2 of 2 files')
            with patch('reader.filedialog.askdirectory', return_value=''):
                app.choose_folder()
            self.assertFalse(app.recursive.get())
            self.assertEqual(len(app.paths), 2)
        finally:
            app.shutdown()

    def test_bad_optional_catalog_does_not_hide_readable_files(self):
        catalog = self.root / '.quiet-reader-library.json'
        app = Reader(self.root / 'bad-catalog-state')
        try:
            app.update()
            app.store.data['folder'] = str(self.root)
            for content in ('{broken', '[]', '{"books": null}'):
                with self.subTest(content=content):
                    catalog.write_text(content, encoding='utf-8')
                    app.refresh()
                    self.assertEqual(app.library_count['text'], '2 of 2 files')
                    self.assertIn('catalog', app.folder_label['text'].lower())
        finally:
            app.shutdown()

    def test_categories_filter_sort_and_persistence(self):
        store = Store(self.root / 'categories')
        store.book(self.pdf).update(display_title='A report', author='Zeta Writer')
        store.book(self.epub).update(display_title='Z book', author='Alpha Author')
        store.set_category(self.pdf, 'Economics')
        store.set_category(self.epub, 'Sci-fi')
        paths = [self.epub, self.pdf]
        self.assertEqual(shelf_paths(paths, store, category='Economics'), [self.pdf])
        self.assertEqual(shelf_paths(paths, store, query='ALPHA'), [self.epub])
        self.assertEqual(shelf_paths(paths, store, sort='Category'), [self.pdf, self.epub])
        self.assertEqual(shelf_paths(paths, store, sort='Author'), [self.epub, self.pdf])
        self.assertEqual(shelf_paths(paths, store, sort='Title'), [self.pdf, self.epub])
        store.set_category(self.pdf, 'My research')
        restored = Store(store.directory)
        self.assertEqual(restored.book(self.pdf)['category'], 'My research')
        self.assertIn('My research', restored.categories())
        restored.set_category(self.pdf, 'Uncategorized')
        self.assertEqual(shelf_paths(paths, restored, category='Uncategorized'), [self.pdf])

    def test_curated_catalog_respects_later_edits(self):
        manifest = {'books': [{'file': self.pdf.name, 'display_title': 'Verified title',
                               'author': 'Real author', 'category': 'EU'},
                              {'file': '../outside.pdf', 'category': 'Ignore'}]}
        (self.root / '.quiet-reader-library.json').write_text(json.dumps(manifest), encoding='utf-8')
        store = Store(self.root / 'catalog-state')
        store.import_catalog(self.root)
        self.assertEqual(library_title(self.pdf, store.book(self.pdf)), 'Verified title')
        store.set_category(self.pdf, 'Politics')
        store.import_catalog(self.root)
        self.assertEqual(store.book(self.pdf)['category'], 'Politics')
        app = Reader(store.directory)
        try:
            app.update()
            app.open_book(self.pdf)
            self.assertEqual(app.book.title, 'Verified title')
            app.show_shelf()
            app.paths = [self.pdf, self.epub]
            app.category_filter.set('Politics')
            app.fill_shelf()
            self.assertEqual(app.library_count['text'], '1 of 2 files')
        finally:
            app.shutdown()

    def test_render_pdf_and_epub(self):
        for path in (self.pdf, self.epub):
            b = Book(path, self.root / 'cache')
            try:
                b.layout(16)
                self.assertGreater(b.doc.page_count, 2)
                for theme in ('Paper', 'White', 'Night'):
                    self.assertGreater(b.image(600, 800, theme).width, 300)
                if b.doc.is_reflowable:
                    b.page = 8
                    fragment = b.doc[b.page].get_text().splitlines()[0]
                    b.layout(22)
                    nearby = ''.join(b.doc[i].get_text() for i in range(max(0, b.page - 1), min(b.page + 2, b.doc.page_count)))
                    self.assertIn(fragment[:30], nearby)
            finally:
                b.close()

    def test_persistence_and_bad_json(self):
        s = Store(self.root / 'state')
        s.book(self.pdf).update(page=2, marks=[{'page': 1, 'fontsize': 16}])
        s.save()
        self.assertEqual(Store(s.directory).book(self.pdf)['page'], 2)
        s.file.write_text('{broken')
        self.assertEqual(Store(s.directory).data, {'books': {}})

    def test_native_ui_navigation_and_resume(self):
        app = Reader(self.root / 'ui-state')
        try:
            app.update()
            app.open_book(self.epub)
            app.update()
            self.assertIsNotNone(app.book)
            app.turn(5)
            saved_page = app.book.page
            mark = app.add_bookmark('An important passage')
            self.assertTrue(app.current_mark())
            app.change_size(2)
            app.theme.set('Night')
            app.render()
            app.show_shelf()
            app.open_book(self.epub)
            self.assertEqual(app.book.fontsize, 18)
            mark = app.store.book(self.epub)['marks'][0]
            app.book.layout(mark['fontsize'])
            app.book.page = mark['page']
            app.render()
            self.assertEqual(app.book.page, saved_page)
            self.assertTrue(app.current_mark())
            app.delete_bookmark(mark)
            self.assertFalse(app.current_mark())
            app.open_book(self.pdf)
            app.turn(999)
            self.assertEqual(app.book.page, 2)
            app.turn(-999)
            self.assertEqual(app.book.page, 0)
        finally:
            app.shutdown()

    def test_named_bookmarks_remain_separate_and_survive_restart(self):
        state_dir = self.root / 'mark-state'
        app = Reader(state_dir)
        try:
            app.update()
            app.open_book(self.pdf)
            first = app.add_bookmark('Opening')
            app.turn(1)
            second = app.add_bookmark('Keep this thought')
            app.rename_bookmark(second, 'Key takeaway')
            app.add_bookmark('Another note on the same page')
            self.assertEqual(len(app.store.book(self.pdf)['marks']), 3)
            app.open_book(self.epub)
            self.assertEqual(app.store.book(self.epub).get('marks', []), [])
            app.add_bookmark('Ebook only')
            self.assertEqual(app.bookmarks_button['text'], 'Saved places (1)')
            app.open_book(self.pdf)
            app.jump_to_mark(first)
            self.assertEqual(app.book.page, 0)
            app.jump_to_mark(second)
            self.assertEqual(app.book.page, 1)
            self.assertEqual(app.bookmarks_button['text'], 'Saved places (3)')
        finally:
            app.shutdown()
        restored = Store(state_dir)
        self.assertEqual(restored.book(self.pdf)['marks'][1]['label'], 'Key takeaway')
        self.assertEqual(len(restored.book(self.epub)['marks']), 1)

    def test_docx_reading_view_and_cache(self):
        path = self.root / 'sample.docx'
        make_docx(path)
        before = path.read_bytes()
        b = Book(path, self.root / 'cache')
        try:
            b.layout(16)
            self.assertTrue(b.doc.is_reflowable)
            text = ''.join(p.get_text() for p in b.doc)
            for phrase in ['Reading a Word document', 'Chapter', 'Notes', 'Reference link text', 'Paragraph 23']:
                self.assertIn(phrase, text)
            b.image(700, 900).save(self.root / 'docx.png')
            self.assertGreater(b.doc.page_count, 1)
            self.assertTrue(any(block['type'] == 1 for page in b.doc for block in page.get_text('dict')['blocks']))
        finally:
            b.close()
        self.assertEqual(before, path.read_bytes())
        first = prepare_file(path, self.root / 'cache').path
        with patch('mammoth.convert_to_html', side_effect=AssertionError('Cache should be reused')):
            self.assertEqual(prepare_file(path, self.root / 'cache').path, first)
        app = Reader(self.root / 'async-state')
        try:
            app.update()
            app.open_book(path)
            deadline = time.monotonic() + 5
            while app._opening and time.monotonic() < deadline:
                app.update()
                time.sleep(.01)
            self.assertIsNotNone(app.book)
            self.assertEqual(app.book.path, path)
        finally:
            app.shutdown()

    def test_markdown_html_and_images(self):
        for extension, content in [('.md', '# Chapter One\n\nReading **bold words**.'),
                                   ('.markdown', '# Chapter One\n\nReading **bold words**.'),
                                   ('.html', '<h1>Chapter One</h1><p>Reading <b>bold words</b>.</p>')]:
            path = self.root / ('sample' + extension)
            path.write_text(content, encoding='utf-8')
            b = Book(path, self.root / 'cache')
            try:
                b.layout(16)
                self.assertIn('Chapter One', b.doc[0].get_text())
                b.image(500, 700)
            finally:
                b.close()
        for extension in ('.png', '.jpg', '.tiff', '.bmp', '.gif', '.webp'):
            with self.subTest(extension=extension):
                path = self.root / ('scan' + extension)
                Image.new('RGB', (300, 400), '#809050').save(path)
                b = Book(path, self.root / 'cache')
                try:
                    self.assertEqual(b.doc.page_count, 1)
                    self.assertGreater(b.image(500, 700).width, 100)
                finally:
                    b.close()

    def test_office_missing_dependency_message(self):
        path = self.root / 'sample.rtf'
        path.write_text(r'{\rtf1\ansi A readable document.}')
        with patch('reader_formats.find_libreoffice', return_value=None):
            with self.assertRaisesRegex(ValueError, 'needs LibreOffice'):
                prepare_file(path, self.root / 'cache')

    def test_multipage_scan_and_old_bookmark(self):
        path = self.root / 'scanned.tiff'
        Image.new('RGB', (300, 400), '#ffffff').save(path, save_all=True,
            append_images=[Image.new('RGB', (300, 400), '#222222')])
        b = Book(path, self.root / 'cache')
        try:
            self.assertEqual(b.doc.page_count, 2)
            b.page = 1
            self.assertEqual(b.image(500, 700, 'White').getpixel((100, 100)), (34, 34, 34))
        finally:
            b.close()
        app = Reader(self.root / 'old-bookmarks')
        try:
            app.update()
            # First-version bookmarks have no UUID. They must remain usable.
            old_mark = {'page': 1, 'fontsize': 16, 'label': 'Old saved place'}
            app.store.book(self.pdf)['marks'] = [old_mark]
            app.open_book(self.pdf)
            app.jump_to_mark(old_mark)
            self.assertEqual(app.book.page, 1)
            app.rename_bookmark(old_mark, 'Still here')
            app.select_saved_tab('Bookmarks')
            app.toggle_bookmarks_panel()
            app.update()
            self.assertFalse(app.bookmarks_panel.winfo_ismapped())
            app.toggle_bookmarks_panel()
            app.update()
            self.assertTrue(app.bookmarks_panel.winfo_ismapped())
        finally:
            app.shutdown()

    @unittest.skipUnless(find_libreoffice(), 'LibreOffice not installed')
    def test_legacy_office_conversion(self):
        path = self.root / 'sample.rtf'
        path.write_text(r'{\rtf1\ansi\b Reading a rich text document\b0\par Page one.\page Page two.}')
        b = Book(path, self.root / 'office-cache')
        try:
            self.assertEqual(b.doc.page_count, 2)
            self.assertIn('rich text', b.doc[0].get_text())
            self.assertIn('Page two', b.doc[1].get_text())
        finally:
            b.close()

    @unittest.skipUnless(os.environ.get('QUIET_READER_SAMPLE'), 'Optional local AZW3 sample')
    def test_supplied_azw3(self):
        path = Path(os.environ['QUIET_READER_SAMPLE'])
        original = path.stat()
        b = Book(path, self.root / 'cache')
        try:
            b.layout(16)
            self.assertGreater(b.doc.page_count, 100)
            self.assertGreater(len(b.doc.get_toc()), 10)
            b.page = 20
            self.assertGreater(len(b.doc[b.page].get_text()), 500)
            self.assertGreater(b.image(650, 900).height, 600)
            b.page = b.doc.page_count - 1
            b.image(650, 900)
        finally:
            b.close()
        self.assertEqual(path.stat().st_mtime_ns, original.st_mtime_ns)


if __name__ == '__main__':
    fitz.TOOLS.mupdf_display_errors(False)
    unittest.main(verbosity=2)

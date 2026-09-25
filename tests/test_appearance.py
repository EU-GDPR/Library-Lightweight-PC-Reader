import unittest
from PIL import Image, ImageChops
from reader_appearance import page_appearance
from tests.test_reading_features import FeatureTests


class ColorTests(unittest.TestCase):
    def test_original_retains_every_pixel_and_paper_preserves_color(self):
        sample = Image.new('RGB', (16, 16), 'white')
        sample.putpixel((2, 2), (230, 30, 40))
        original = sample.tobytes()
        self.assertEqual(page_appearance(sample, 'Original', warmth=100, texture=True).tobytes(), original)
        paper = page_appearance(sample, 'Paper', warmth=100)
        self.assertGreater(paper.getpixel((2, 2))[0], paper.getpixel((2, 2))[1] * 3)
        self.assertLess(paper.getpixel((0, 0))[2], 220)
        self.assertEqual(page_appearance(sample, 'Paper', warmth=0).tobytes(), original)
        self.assertEqual(sample.tobytes(), original)

    def test_grain_is_subtle_deterministic_and_night_is_dark(self):
        sample = Image.new('RGB', (300, 300), 'white')
        smooth = page_appearance(sample, 'Paper')
        grain = page_appearance(sample, 'Paper', texture=True)
        self.assertEqual(grain.tobytes(), page_appearance(sample, 'Paper', texture=True).tobytes())
        extremes = ImageChops.difference(smooth, grain).getextrema()
        self.assertTrue(all(0 < maximum <= 3 for _, maximum in extremes))
        self.assertLess(max(page_appearance(sample, 'Night').getpixel((0, 0))), 60)


class AppearanceTests(FeatureTests):
    # Reuse the disposable document setup, without rerunning inherited feature cases.
    def test_focus_restores_sidebar_and_position(self):
        self.continuous()
        app = self.app
        app.select_saved_tab('Notes')
        app.turn(20)
        app.toggle_focus()
        self.settle()
        self.assertEqual(app.book.page, 20)
        self.assertFalse(app.reader_top.winfo_ismapped())
        self.assertFalse(app.bookmarks_panel.winfo_ismapped())
        self.assertTrue(app.focus_exit.winfo_ismapped())
        app.escape()
        self.settle()
        self.assertTrue(app.reader_top.winfo_ismapped())
        self.assertTrue(app.bookmarks_panel.winfo_ismapped())
        self.assertEqual(app.book.page, 20)

    def test_appearance_changes_and_recent_book_survive_reopen(self):
        app = self.app
        self.continuous(self.epub)
        app.turn(8)
        app.warmth.set(90)
        app.texture.set(True)
        app.render()
        self.settle()
        signature = app.continuous.signature
        app.warmth.set(0)
        app.render()
        self.assertNotEqual(signature, app.continuous.signature)
        app.theme.set('Original')
        app.render()
        app.show_appearance()
        self.settle()
        self.assertTrue(app._appearance_dialog.winfo_exists())
        app._appearance_dialog.destroy()
        app.show_shelf()
        self.assertEqual(app.last_book_path(), self.epub)
        app.resume_last_book()
        self.assertEqual(app.book.path, self.epub)
        self.assertEqual(app.book.page, 8)
        self.assertEqual(app.store.data['theme'], 'Original')


# Keep this module's suite specific to appearance, not its fixture superclass.
def load_tests(loader, tests, pattern):
    suite = loader.loadTestsFromTestCase(ColorTests)
    for name in ('test_focus_restores_sidebar_and_position', 'test_appearance_changes_and_recent_book_survive_reopen'):
        suite.addTest(AppearanceTests(name))
    return suite

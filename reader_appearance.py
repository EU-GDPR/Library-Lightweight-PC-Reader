"""Reading appearance without extra assets or dependencies."""
from functools import lru_cache
import random
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageChops, ImageOps

PALETTES = {
    'Paper': ('#e7e3d9', '#f6f0e1', '#332e27'),
    'Original': ('#e5e7e8', '#ffffff', '#202124'),
    'White': ('#e5e7e8', '#ffffff', '#202124'),  # Existing saved settings.
    'Night': ('#171b1c', '#242b2d', '#d8ddd7'),
}


@lru_cache(maxsize=1)
def grain_tile():
    rng = random.Random(7)
    tile = Image.new('RGB', (128, 128))
    tile.putdata([(v, v, v) for v in (rng.choice((252, 253, 254, 255, 255, 255)) for _ in range(128 * 128))])
    return tile


def page_appearance(image, theme='Paper', warmth=45, texture=False, keep_colors=True):
    if theme in ('Original', 'White'):
        return image
    if theme == 'Night':
        return ImageOps.colorize(ImageOps.grayscale(image), '#d8ddd7', '#242b2d')
    amount = max(0, min(100, float(warmth))) / 100
    paper = tuple(round(255 + (target - 255) * amount) for target in (247, 224, 184))
    if keep_colors:
        result = ImageChops.multiply(image, Image.new('RGB', image.size, paper))
    else:
        result = ImageOps.colorize(ImageOps.grayscale(image), '#292820', paper)
    if texture:
        grain = Image.new('RGB', image.size)
        tile = grain_tile()
        for y in range(0, image.height, 128):
            for x in range(0, image.width, 128):
                grain.paste(tile, (x, y))
        result = ImageChops.multiply(result, grain)
    return result


class AppearanceMixin:
    def appearance_options(self):
        return dict(warmth=self.warmth.get(), texture=self.texture.get(), keep_colors=self.keep_colors.get())

    def appearance_signature(self):
        return (self.theme.get(), round(self.warmth.get()), self.texture.get(), self.keep_colors.get())

    def show_appearance(self):
        previous = getattr(self, '_appearance_dialog', None)
        if previous and previous.winfo_exists():
            previous.lift()
            return
        self.sync_position()
        popup = self._appearance_dialog = tk.Toplevel(self)
        popup.title('Appearance')
        popup.geometry(f'420x520+{self.winfo_rootx() + max(0, (self.winfo_width() - 420) // 2)}+{self.winfo_rooty() + max(0, (self.winfo_height() - 520) // 2)}')
        popup.resizable(False, False)
        popup.transient(self)
        popup.configure(bg='#f4f2ec')
        panel = tk.Frame(popup, bg='#f4f2ec', padx=24, pady=20)
        panel.pack(fill='both', expand=True)
        tk.Label(panel, text='Make it comfortable', font=('Georgia', 21), bg='#f4f2ec', fg='#303b32').pack(anchor='w', pady=(0, 18))
        themes = tk.Frame(panel, bg='#f4f2ec')
        themes.pack(fill='x')
        for name in ('Original', 'Paper', 'Night'):
            ttk.Radiobutton(themes, text=name, value=name, variable=self.theme, command=lambda: change()).pack(side='left', padx=(0, 18))
        hint = tk.Label(panel, wraplength=360, justify='left', bg='#f4f2ec', fg='#64715a', font=('Segoe UI', 9))
        hint.pack(fill='x', pady=(12, 18))
        tk.Label(panel, text='Paper warmth', bg='#f4f2ec', fg='#303b32').pack(anchor='w')
        warmth = ttk.Scale(panel, from_=0, to=100, variable=self.warmth, command=lambda _: change())
        warmth.pack(fill='x', pady=6)
        tk.Label(panel, text='Cool                                              Warm', bg='#f4f2ec', fg='#64715a', font=('Segoe UI', 9)).pack(fill='x')
        colors = ttk.Checkbutton(panel, text='Keep document colors', variable=self.keep_colors, command=lambda: change())
        colors.pack(anchor='w', pady=(12, 6))
        grain = ttk.Checkbutton(panel, text='Subtle paper grain', variable=self.texture, command=lambda: change())
        grain.pack(anchor='w', pady=(0, 18))
        row = tk.Frame(panel, bg='#f4f2ec')
        row.pack(fill='x', pady=(0, 14))
        tk.Label(row, text='Reading layout', bg='#f4f2ec', fg='#303b32').pack(side='left')
        layout = ttk.Combobox(row, textvariable=self.reading_mode, values=['Pages', 'Continuous'], state='readonly', width=13)
        layout.pack(side='right')
        layout.bind('<<ComboboxSelected>>', self.change_reading_mode)
        size = tk.Frame(panel, bg='#f4f2ec')
        size.pack(fill='x')
        tk.Label(size, text='Text size' if self.book and self.book.doc.is_reflowable else 'Page zoom', bg='#f4f2ec', fg='#303b32').pack(side='left')
        ttk.Button(size, text='+', width=4, command=lambda: self.change_size(1)).pack(side='right')
        ttk.Button(size, text='−', width=4, command=lambda: self.change_size(-1)).pack(side='right', padx=5)
        ttk.Button(panel, text='Done', command=popup.destroy).pack(side='bottom', anchor='e', pady=(14, 0))
        def change():
            paper = self.theme.get() == 'Paper'
            for widget in (warmth, colors, grain):
                widget.configure(state='normal' if paper else 'disabled')
            hint.configure(text={'Original': 'Unchanged document colors, including photos and diagrams.',
                                 'Paper': 'A warmer page. Colors stay visible; grain is optional.',
                                 'Night': 'A dark page with light text for a dim room.'}[self.theme.get()])
            self.sync_position()
            self.schedule_render()
        popup.bind('<Escape>', lambda e: popup.destroy())
        change()

    def toggle_focus(self, event=None):
        if not self.book or not self.reading.winfo_ismapped():
            return
        self.sync_position()
        self.focus_reading = not self.focus_reading
        if self.focus_reading:
            self.reader_top.pack_forget()
            self.reader_tools.pack_forget()
            self.reader_hint.pack_forget()
            self.bookmarks_panel.pack_forget()
            self.focus_exit.place(relx=1, x=-22, y=10, anchor='ne')
        else:
            before = self.format_notice if self.format_notice.winfo_manager() else self.body
            self.reader_tools.pack(fill='x', before=before)
            self.reader_top.pack(fill='x', before=self.reader_tools)
            self.reader_hint.pack(pady=(0, 5))
            if self.bookmarks_visible:
                self.bookmarks_panel.pack(side='right', fill='y', before=self.canvas.master)
            self.focus_exit.place_forget()
        self.canvas.focus_set()

    def apply_reader_colors(self):
        """Keep night-mode controls readable without changing the library theme."""
        night = self.theme.get() == 'Night'
        def visit(widget):
            if widget != self.canvas and isinstance(widget, (tk.Frame, tk.Label, tk.Button, tk.Canvas)):
                if not hasattr(widget, '_day_colors'):
                    widget._day_colors = {key: widget.cget(key) for key in ('bg', 'fg', 'activebackground', 'activeforeground') if key in widget.keys()}
                colors = dict(widget._day_colors)
                if night:
                    for key, value in colors.items():
                        if key in ('bg', 'activebackground'):
                            colors[key] = '#33473f' if value == '#e5ecdf' else '#242d2e'
                        else:
                            colors[key] = '#9dcbb1' if value == '#326650' else '#d8ddd7'
                widget.configure(**colors)
            for child in widget.winfo_children():
                visit(child)
        visit(self.reading)
        if getattr(self, '_chrome_night', None) != night:
            self._chrome_night = night
            style = ttk.Style(self)
            style.configure('Reader.TButton', background='#242d2e' if night else '#f4f2ec',
                            foreground='#d8ddd7' if night else '#3f5040', bordercolor='#242d2e' if night else '#d8dbd1')
            style.map('Reader.TButton', background=[('active', '#34423d' if night else '#e7ecdf')],
                      foreground=[('disabled', '#747f78')])
        def buttons(widget):
            for child in widget.winfo_children():
                if isinstance(child, ttk.Button) and child not in (self.marks_tab_button, self.notes_tab_button):
                    child.configure(style='Reader.TButton')
                buttons(child)
        buttons(self.reading)

"""A bounded, visible-page canvas for continuous reading (Tk/MuPDF main thread)."""
from bisect import bisect_right
from PIL import ImageTk


class ContinuousPages:
    def __init__(self, reader):
        self.reader = reader
        self.canvas = reader.canvas
        self.signature = None
        self.photos = {}
        self.tops = []
        self.sizes = []
        self.total = 1
        self.job = None
        self.updating = False

    def clear(self):
        if self.job:
            self.reader.after_cancel(self.job)
            self.job = None
        self.signature = None
        self.photos.clear()
        self.tops.clear()
        self.canvas.delete('all')

    def show(self):
        app, canvas = self.reader, self.canvas
        book = app.book
        width, height = max(300, canvas.winfo_width()), max(300, canvas.winfo_height())
        signature = (id(book), book.fontsize, book.doc.page_count, width, height, app.zoom, app.appearance_signature())
        self.updating = True
        try:
            if signature != self.signature:
                self.clear()
                self.signature = signature
                self.sizes = []
                top = 18
                target_width = min(width - 64, 900) * app.zoom
                # Reflowable pages share a rectangle. Fixed-layout pages can vary in size.
                first_rect = book.doc[0].rect if book.doc.is_reflowable else None
                for number in range(book.doc.page_count):
                    rect = first_rect or book.doc[number].rect
                    scale = min(4, max(.15, target_width / rect.width))
                    w, h = round(rect.width * scale), round(rect.height * scale)
                    self.tops.append(top)
                    self.sizes.append((w, h))
                    top += h + 24
                # Bottom padding lets the last page align with the top, too.
                self.total = max(top, self.tops[-1] + height)
                self.extent = max(width, max(w for w, _ in self.sizes) + 48)
                canvas.configure(scrollregion=(0, 0, self.extent, self.total), yscrollincrement=24)
            offset = max(0, min(.99, app._page_offset))
            y = self.tops[book.page] - 18 + offset * self.sizes[book.page][1]
            # No integer scroll increment: preserve exact note/bookmark anchors.
            canvas.configure(yscrollincrement=0)
            canvas.yview_moveto(y / self.total)
            self.paint(track=False)
        finally:
            self.updating = False

    def schedule(self):
        if self.updating or not self.signature or self.job:
            return
        self.job = self.reader.after(20, self.paint)

    def paint(self, track=True):
        self.job = None
        app, canvas = self.reader, self.canvas
        if not self.signature or not app.book or app.reading_mode.get() != 'Continuous' or not app.reading.winfo_ismapped():
            return
        top = max(0, canvas.canvasy(0))
        bottom = top + canvas.winfo_height()
        first = max(0, bisect_right(self.tops, top) - 1)
        last = min(len(self.tops) - 1, bisect_right(self.tops, bottom))
        visible = set(range(max(0, first - 1), min(len(self.tops), last + 2)))
        for number in list(self.photos):
            if number not in visible:
                canvas.delete(f'page-{number}')
                del self.photos[number]
        for number in sorted(visible):
            if number in self.photos:
                continue
            w, h = self.sizes[number]
            im = app.book.image(w, h, app.theme.get(), page_number=number, **app.appearance_options())
            self.photos[number] = photo = ImageTk.PhotoImage(im)
            x, y = max(24, (self.extent - im.width) // 2), self.tops[number]
            tag = f'page-{number}'
            canvas.create_rectangle(x + 3, y + 4, x + im.width + 3, y + im.height + 4,
                                    fill='#111718' if app.theme.get() == 'Night' else '#cec9bf', outline='', tags=tag)
            canvas.create_image(x, y, image=photo, anchor='nw', tags=tag)
        if track:
            current = max(0, min(len(self.tops) - 1, bisect_right(self.tops, top + 19) - 1))
            changed = current != app.book.page
            app.book.page = current
            app._page_offset = max(0, min(.99, (top + 18 - self.tops[current]) / self.sizes[current][1]))
            app.update_reading_labels()
            if changed:
                app.render_bookmarks()
            app.schedule_position_save()

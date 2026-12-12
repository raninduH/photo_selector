"""Photo Selector: browse a folder of photos and copy the ones you pick.

Both folders can be changed on the Settings tab.
The destination folder is the only record of what is selected, so selections
survive restarts and always match what is really on disk.
"""
import bisect
import ctypes
import json
import os
import queue
import shutil
import sys
import threading
import tkinter as tk
from collections import OrderedDict
from tkinter import font as tkfont
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageDraw, ImageOps, ImageTk

# Used until other folders are saved on the Settings tab.
SOURCE_DIR = r"C:\Users\Admin\Downloads\wetransfer_dec-10_2026-12-10_2119"
DEST_DIR = r"C:\Users\Admin\Downloads\selected_photos"
LIST_NAME = "selected_images.txt"
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff")

BG = "#0f1115"
SURFACE = "#171a21"
RAISED = "#232833"
TEXT = "#e8eaf0"
MUTED = "#8b93a3"
BLUE, BLUE_HOVER = "#2f6feb", "#4a84f5"
GREEN = "#1f9d55"
RED, RED_HOVER = "#d93a45", "#e9535d"
RED_OFF, RED_OFF_TEXT = "#2b1d22", "#7d5359"
GREY = "#3a404c"


# ---------------------------------------------------------------- files

def list_images(folder):
    try:
        with os.scandir(folder) as entries:
            names = [e.name for e in entries
                     if e.is_file() and e.name.lower().endswith(EXTENSIONS)]
    except FileNotFoundError:
        return []
    return sorted(names, key=str.lower)


def load_settings():
    """Return the saved (source, dest) folders, or the defaults."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        source, dest = data["source"], data["dest"]
        if isinstance(source, str) and isinstance(dest, str) and source and dest:
            return source, dest
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return SOURCE_DIR, DEST_DIR


def save_settings(source, dest):
    with open(SETTINGS_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"source": source, "dest": dest}, f, indent=2)
    os.replace(SETTINGS_FILE + ".tmp", SETTINGS_FILE)


class Library:
    def __init__(self, source, dest):
        self.source, self.dest = os.path.abspath(source), os.path.abspath(dest)
        if os.path.normcase(os.path.realpath(self.source)) == os.path.normcase(os.path.realpath(self.dest)):
            raise ValueError("The two folders must be different.")
        if not os.path.isdir(self.source):
            raise ValueError(f"Photo folder not found:\n{self.source}")
        os.makedirs(self.dest, exist_ok=True)
        self.names = list_images(self.source)
        self.selected = set()
        self.refresh()

    def refresh(self):
        """Re-read the destination folder and bring the name list up to date."""
        files = list_images(self.dest)
        self.selected = {n.lower() for n in files}
        text = "".join(name + "\n" for name in files)
        path = os.path.join(self.dest, LIST_NAME)
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return
        except (OSError, UnicodeError):
            pass
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(path + ".tmp", path)

    def is_selected(self, name):
        return name.lower() in self.selected

    def select(self, name):
        target = os.path.join(self.dest, name)
        partial = target + ".part"
        try:
            # Copy under a temporary name so a failed copy never looks selected.
            shutil.copy2(os.path.join(self.source, name), partial)
            os.replace(partial, target)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
            self.refresh()

    def remove(self, name):
        """Delete the copy only. The source folder is never modified."""
        try:
            os.remove(os.path.join(self.dest, name))
        except FileNotFoundError:
            pass
        finally:
            self.refresh()


# ---------------------------------------------------------------- loading

def load_image(path, width, height):
    with Image.open(path) as im:
        # JPEGs can be decoded at reduced size: much faster and lighter.
        side = max(width, height)
        im.draft("RGB", (side, side))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((width, height), Image.Resampling.BILINEAR, reducing_gap=2.0)
        return im.convert("RGB")


class Loader:
    """One background thread. Photos for the viewer go before thumbnails."""

    def __init__(self):
        self.results = queue.Queue()
        self._jobs = {"view": [], "thumb": []}
        self._active = None
        self._cond = threading.Condition()
        threading.Thread(target=self._run, daemon=True).start()

    def request(self, kind, jobs):
        """Replace the pending jobs of one kind, so stale ones are dropped."""
        with self._cond:
            self._jobs[kind] = [(kind, j) for j in jobs if (kind, j) != self._active]
            self._cond.notify()

    def busy(self):
        with self._cond:
            return bool(self._active or self._jobs["view"] or self._jobs["thumb"]
                        or not self.results.empty())

    def _run(self):
        while True:
            with self._cond:
                while not (self._jobs["view"] or self._jobs["thumb"]):
                    self._cond.wait()
                self._active = (self._jobs["view"] or self._jobs["thumb"]).pop(0)
            kind, (path, width, height) = self._active
            try:
                image = load_image(path, width, height)
            except Exception:
                image = None
            with self._cond:
                self.results.put((kind, (path, width, height), image))
                self._active = None


class LRU(OrderedDict):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def put(self, key, value):
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.limit:
            self.popitem(last=False)


# ---------------------------------------------------------------- drawing

_shapes = {}


def rounded(width, height, radius, fill, behind, outline=None, border=0):
    """Anti-aliased rounded rectangle (Tk canvas shapes are jagged)."""
    key = (width, height, radius, fill, behind, outline, border)
    if key not in _shapes:
        big = Image.new("RGB", (width * 4, height * 4), behind)
        ImageDraw.Draw(big).rounded_rectangle(
            (0, 0, width * 4 - 1, height * 4 - 1), radius * 4, fill=fill,
            outline=outline, width=border * 4)
        _shapes[key] = ImageTk.PhotoImage(big.resize((width, height), Image.Resampling.LANCZOS))
    return _shapes[key]


class Button(tk.Canvas):
    def __init__(self, master, width, height, font, command, behind):
        super().__init__(master, width=width, height=height, bg=behind,
                         highlightthickness=0, bd=0)
        self.size, self.font, self.command, self.behind = (width, height), font, command, behind
        self.look = ("", GREY, GREY, TEXT, False)
        self.hover = False
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Button-1>", lambda e: self.look[4] and self.command())

    def set(self, text, fill, hover_fill=None, fg=TEXT, enabled=True):
        self.look = (text, fill, hover_fill or fill, fg, enabled)
        self._draw()

    def _set_hover(self, on):
        self.hover = on
        self._draw()

    def _draw(self):
        text, fill, hover_fill, fg, enabled = self.look
        width, height = self.size
        color = hover_fill if self.hover and enabled else fill
        self.delete("all")
        self.create_image(0, 0, anchor="nw",
                          image=rounded(width, height, height // 4, color, self.behind))
        self.create_text(width // 2, height // 2, text=text, fill=fg, font=self.font)
        self.configure(cursor="hand2" if enabled else "arrow")


# ---------------------------------------------------------------- app

class App:
    def __init__(self, root, source, dest):
        self.root = root
        self.lib, self.folders, problem = None, (source, dest), ""
        try:
            self.lib = Library(source, dest)
        except (OSError, ValueError) as error:
            problem = str(error)
        self.scale = root.winfo_fpixels("1i") / 96
        self.font = ("Segoe UI", -self.px(14))
        self.bold = ("Segoe UI Semibold", -self.px(15))
        self.small = ("Segoe UI", -self.px(12))
        self._measure = tkfont.Font(font=self.font)
        self.index = 0             # position on the Selection and All photos tabs
        self.review_index = 0      # position on the Selected tab, kept separately
        self._delete_held = False
        self.tab = "select"
        self.shown = None          # name of the photo currently on screen
        self.views = LRU(5)        # screen-sized photos: current and neighbours
        self.thumbs = LRU(300)
        self.loader = Loader()
        self.offset = 0            # grid scroll position in pixels
        self._polling = False
        self._resize_job = None
        self._build()
        if self.lib:
            self.show_tab("select")
        else:
            self.show_tab("settings")
            self._set_status(problem, RED_HOVER)

    def px(self, value):
        return round(value * self.scale)

    # ---- layout
    def _build(self):
        root, px = self.root, self.px
        root.title("Photo Selector")
        icon = Image.new("RGBA", (64, 64))
        draw = ImageDraw.Draw(icon)
        draw.rounded_rectangle((2, 2, 61, 61), 14, fill=BLUE)
        draw.line((17, 34, 28, 45, 48, 21), fill="white", width=7, joint="curve")
        self._icon = ImageTk.PhotoImage(icon)
        root.iconphoto(True, self._icon)
        root.configure(bg=BG)
        width = min(px(1200), root.winfo_screenwidth() - px(80))
        height = min(px(800), root.winfo_screenheight() - px(120))
        root.geometry(f"{width}x{height}")
        root.minsize(min(px(1060), width), px(480))

        bar = tk.Frame(root, bg=SURFACE, height=px(64))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.tab_buttons = {}
        for key, label in (("select", "Selection"), ("grid", "All photos"),
                           ("review", "Selected"), ("settings", "Settings")):
            button = Button(bar, px(102), px(38), self.bold,
                            lambda k=key: self.show_tab(k), SURFACE)
            button.pack(side="left", padx=(px(12) if key == "select" else px(4), 0))
            self.tab_buttons[key] = (button, label)
        self.select_button = Button(bar, px(132), px(40), self.bold, self.select_current, SURFACE)
        self.remove_button = Button(bar, px(108), px(40), self.bold, self.remove_current, SURFACE)
        self.count_badge = Button(bar, px(160), px(40), self.bold,
                                  lambda: self.show_tab("review"), SURFACE)
        self.info = tk.Label(bar, bg=SURFACE, fg=MUTED, font=self.font, anchor="w")
        self.info.pack(side="left", padx=px(20))

        self.body = tk.Frame(root, bg=BG)
        self.body.pack(fill="both", expand=True)

        self.viewer = tk.Canvas(self.body, bg=BG, highlightthickness=0)
        self.viewer.bind("<Configure>", self._resized)
        self.prev_button = Button(self.viewer, px(44), px(64), ("Segoe UI", -px(30)),
                                  lambda: self.step(-1), BG)
        self.next_button = Button(self.viewer, px(44), px(64), ("Segoe UI", -px(30)),
                                  lambda: self.step(1), BG)

        self.grid_frame = tk.Frame(self.body, bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Dark.Vertical.TScrollbar", background=GREY, troughcolor=BG,
                        bordercolor=BG, lightcolor=GREY, darkcolor=GREY,
                        arrowcolor=MUTED, width=px(14), arrowsize=px(14))
        style.map("Dark.Vertical.TScrollbar", background=[("active", MUTED)])
        self.scrollbar = ttk.Scrollbar(self.grid_frame, style="Dark.Vertical.TScrollbar",
                                       command=self._scroll_command)
        self.scrollbar.pack(side="right", fill="y")
        self.gallery = tk.Canvas(self.grid_frame, bg=BG, highlightthickness=0)
        self.gallery.pack(side="left", fill="both", expand=True)
        self.gallery.bind("<Configure>", self._resized)
        self.gallery.bind("<Button-1>", self._grid_click)
        self.gallery.bind("<MouseWheel>",
                          lambda e: self._scroll_to(self.offset - e.delta / 120 * px(90)))

        self._build_settings()

        for key, action in (
                ("<Left>", lambda: self.step(-1)),
                ("<Right>", lambda: self.step(1)),
                ("<Up>", lambda: self.step_row(-1)),
                ("<Down>", lambda: self.step_row(1)),
                ("<Home>", lambda: self.jump(0)),
                ("<End>", lambda: self.jump(sys.maxsize)),
                ("<space>", self.select_current),
                ("<Return>", self.enter),
                ("<Delete>", self._delete_key)):
            root.bind(key, lambda e, a=action: a())
        root.bind("<KeyRelease-Delete>", lambda e: setattr(self, "_delete_held", False))
        root.bind("<FocusIn>", self._focused)

    def _build_settings(self):
        px = self.px
        self.settings_frame = tk.Frame(self.body, bg=BG)
        form = tk.Frame(self.settings_frame, bg=BG)
        form.place(relx=0.5, y=px(40), anchor="n", width=px(680))
        self.entries = []
        for title, hint in (
                ("Photo folder", "The photos you want to look through."),
                ("Selected photos folder",
                 "Selected photos are copied here, together with the list of their names.")):
            tk.Label(form, text=title, bg=BG, fg=TEXT, font=self.bold).pack(anchor="w")
            tk.Label(form, text=hint, bg=BG, fg=MUTED, font=self.small).pack(anchor="w")
            row = tk.Frame(form, bg=BG)
            row.pack(fill="x", pady=(px(8), px(24)))
            entry = tk.Entry(row, bg=SURFACE, fg=TEXT, insertbackground=TEXT, font=self.font,
                             relief="flat", highlightthickness=1, highlightbackground=GREY,
                             highlightcolor=BLUE, selectbackground=BLUE)
            browse = Button(row, px(100), px(38), self.bold,
                            lambda e=entry: self._browse(e), BG)
            browse.set("Browse…", RAISED, GREY)
            browse.pack(side="right", padx=(px(10), 0))
            entry.pack(side="left", fill="x", expand=True, ipady=px(8))
            entry.bind("<Return>", lambda e: self.apply_settings() or "break")
            self.entries.append(entry)
        self.save_button = Button(form, px(132), px(40), self.bold, self.apply_settings, BG)
        self.save_button.set("Save", BLUE, BLUE_HOVER)
        self.save_button.pack(anchor="w")
        self.status = tk.Label(form, bg=BG, fg=MUTED, font=self.font,
                               justify="left", wraplength=px(680))
        self.status.pack(anchor="w", pady=(px(14), 0))
        tk.Label(form, text="Changing folders does not move or delete any photos.",
                 bg=BG, fg=MUTED, font=self.small).pack(anchor="w", pady=(px(14), 0))

    def _show_folders(self):
        for entry, folder in zip(self.entries, self.folders):
            entry.delete(0, "end")
            entry.insert(0, folder)
            entry.xview_moveto(1)

    def _set_status(self, text, color):
        self.status.configure(text=text, fg=color)

    def _browse(self, entry):
        current = entry.get().strip().strip('"')
        chosen = filedialog.askdirectory(
            parent=self.root,
            initialdir=current if os.path.isdir(current) else os.path.expanduser("~"))
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, os.path.normpath(chosen))
            self._set_status("Press Save to use the new folder.", MUTED)

    def apply_settings(self):
        # Explorer's "Copy as path" wraps paths in quotes.
        source, dest = (e.get().strip().strip('"') for e in self.entries)
        if not source or not dest:
            self._set_status("Please choose both folders.", RED_HOVER)
            return
        source, dest = os.path.abspath(source), os.path.abspath(dest)
        try:
            if not self._confirm_dest(source, dest):
                return
            library = Library(source, dest)
        except (OSError, ValueError) as error:
            self._set_status(str(error), RED_HOVER)
            return
        self.lib, self.folders = library, (source, dest)
        self.index = self.offset = 0
        self.shown = None
        self.views.clear()
        self.thumbs.clear()
        self._show_folders()
        try:
            save_settings(source, dest)
        except OSError as error:
            self._set_status(f"Folders changed, but they could not be saved:\n{error}", RED_HOVER)
            return
        self._set_status(f"Saved. {len(library.names)} photos found.", "#3ecf7a")

    def _confirm_dest(self, source, dest):
        """Warn before adopting a folder where Remove could delete existing photos."""
        old = os.path.normcase(os.path.abspath(self.folders[1]))
        if os.path.normcase(dest) == old or os.path.normcase(dest) == os.path.normcase(source):
            return True
        clashes = {n.lower() for n in list_images(source)} & {n.lower() for n in list_images(dest)}
        return not clashes or messagebox.askyesno(
            "Photo Selector",
            f"This folder already holds {len(clashes)} photo(s) with the same names as photos "
            "in the photo folder.\n\nThey will show as Selected, and Remove will permanently "
            "delete them from this folder.\n\nUse this folder?",
            icon="warning", default="no", parent=self.root)

    # ---- navigation
    @property
    def name(self):
        if not self.lib or not self.lib.names:
            return None
        index = self._current()
        return None if index is None else self.lib.names[index]

    def _playlist(self):
        """Indexes of the photos the viewer steps through."""
        if self.tab == "review":
            return [i for i, n in enumerate(self.lib.names) if self.lib.is_selected(n)]
        return range(len(self.lib.names))

    def _current(self, playlist=None):
        """Index of the photo to show, or None if there is nothing to show."""
        if self.tab != "review":
            return self.index if self.lib.names else None
        playlist = self._playlist() if playlist is None else playlist
        if not playlist:
            return None
        # After a removal this lands on the next selected photo, else the last one.
        return playlist[min(bisect.bisect_left(playlist, self.review_index), len(playlist) - 1)]

    def show_tab(self, tab):
        if not self.lib:
            tab = "settings"
        entering = tab != self.tab
        self.tab = tab
        if tab == "review" and entering:
            self.review_index = self.index
        for key, (button, label) in self.tab_buttons.items():
            active = key == tab
            button.set(label, RAISED if active else SURFACE, RAISED,
                       TEXT if active else MUTED)
        for frame in (self.viewer, self.grid_frame, self.settings_frame,
                      self.select_button, self.remove_button, self.count_badge):
            frame.pack_forget()
        self.root.focus_set()
        # Packed before the info text, so a narrow window trims the text, not the buttons.
        if tab in ("select", "review"):
            if tab == "select":
                self.select_button.pack(side="right", padx=(0, self.px(16)), before=self.info)
                self.remove_button.pack(side="right", padx=(0, self.px(10)), before=self.info)
            else:
                self.remove_button.pack(side="right", padx=(0, self.px(16)), before=self.info)
            self.viewer.pack(fill="both", expand=True)
            self.loader.request("thumb", [])
        elif tab == "grid":
            self.count_badge.pack(side="right", padx=(0, self.px(16)), before=self.info)
            self.grid_frame.pack(fill="both", expand=True)
        else:
            self.settings_frame.pack(fill="both", expand=True)
            self.loader.request("view", [])
            self.loader.request("thumb", [])
            if entering:   # keep what is being typed when already here
                self._show_folders()
                if self.lib:
                    self._set_status("", MUTED)
        self.root.update_idletasks()
        if tab == "grid":
            self._reveal()
        self.redraw()

    def go(self, index):
        if self.tab == "settings" or not self.lib.names:
            return
        self.index = max(0, min(index, len(self.lib.names) - 1))
        if self.tab == "grid":
            self._reveal()
        self.redraw()

    def jump(self, position):
        """Go to a position within the photos being stepped through."""
        if self.tab != "review":
            self.go(position)
            return
        playlist = self._playlist()
        if playlist:
            self.review_index = playlist[max(0, min(position, len(playlist) - 1))]
            self.redraw()

    def step(self, amount):
        if self.tab != "review":
            self.go(self.index + amount)
            return
        playlist = self._playlist()
        if playlist:
            self.jump(playlist.index(self._current(playlist)) + amount)

    def step_row(self, direction):
        if self.tab == "grid":
            self.go(self.index + direction * self._layout()[0])

    def enter(self):
        if self.tab == "grid":
            self.show_tab("select")
        else:
            self.select_current()

    # ---- actions
    def select_current(self):
        # Only a photo that is actually on screen can be selected.
        if self.tab != "select" or not self.name or self.shown != self.name:
            return
        if not self.lib.is_selected(self.name):
            self._change(self.lib.select, self.name)

    def _delete_key(self):
        # On the Selected tab the next photo slides in, so a held key must not repeat.
        if self.tab != "review" or not self._delete_held:
            self._delete_held = True
            self.remove_current()

    def remove_current(self):
        if self.tab == "review" and self.shown != self.name:
            return
        if self.tab in ("select", "review") and self.name and self.lib.is_selected(self.name):
            self._change(self.lib.remove, self.name)

    def _change(self, action, name):
        try:
            action(name)
        except OSError as error:
            messagebox.showerror("Photo Selector", f"Could not update {name}:\n{error}")
        self.redraw()

    def _focused(self, event):
        if event.widget is self.root and self.lib:
            before = set(self.lib.selected)
            try:
                self.lib.refresh()
            except OSError:
                return
            if before != self.lib.selected:
                self.redraw()

    # ---- drawing
    def redraw(self):
        if self.tab == "settings":
            self.info.configure(text="")
            return
        total = len(self.lib.names)
        chosen = sum(self.lib.is_selected(n) for n in self.lib.names)
        if self.tab == "select":
            position = f"{self.index + 1} of {total}   ·   {self.name}   ·   " if total else ""
            self.info.configure(text=f"{position}{chosen} selected")
            self._draw_viewer()
        elif self.tab == "review":
            playlist = self._playlist()
            self.info.configure(
                text=f"{playlist.index(self._current(playlist)) + 1} of {chosen}   ·   {self.name}"
                if playlist else "")
            self._draw_viewer()
        else:
            self.info.configure(text=f"{total} photos")
            self.count_badge.set(f"✓  {chosen} selected  ›" if chosen else "0 selected",
                                 GREEN if chosen else GREY, "#27b866", enabled=bool(chosen))
            self._draw_grid()
        self._poll()

    def _draw_buttons(self):
        ready = bool(self.name) and self.shown == self.name
        selected = bool(self.name) and self.lib.is_selected(self.name)
        if self.tab == "review":
            if ready:
                self.remove_button.set("Remove", RED, RED_HOVER)
            else:
                self.remove_button.set("Remove", RED_OFF, fg=RED_OFF_TEXT, enabled=False)
        elif selected:
            self.select_button.set("✓  Selected", GREEN, enabled=False)
            self.remove_button.set("Remove", RED, RED_HOVER)
        else:
            self.select_button.set("Select", BLUE, BLUE_HOVER, enabled=ready)
            self.remove_button.set("Remove", RED_OFF, fg=RED_OFF_TEXT, enabled=False)

    def _view_job(self, index):
        width = max(1, self.viewer.winfo_width() - self.px(136))
        height = max(1, self.viewer.winfo_height() - self.px(32))
        return (os.path.join(self.lib.source, self.lib.names[index]), width, height)

    def _draw_viewer(self):
        canvas = self.viewer
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.delete("all")
        self.shown = None
        playlist = self._playlist()
        if not playlist:
            message = (f"No photos found in\n{self.lib.source}" if not self.lib.names
                       else "No selected photos to show")
            canvas.create_text(width // 2, height // 2, fill=MUTED, font=self.bold,
                               text=message, justify="center")
            self._draw_buttons()
            return
        index = self._current(playlist)
        position = playlist.index(index)
        if self.tab == "review":
            self.review_index = index
        job = self._view_job(index)
        if job in self.views:
            self.views.move_to_end(job)
            photo = self.views[job]
            if photo:
                canvas.create_image(width // 2, height // 2, image=photo)
            else:
                canvas.create_text(width // 2, height // 2, fill=MUTED, font=self.bold,
                                   text="This image could not be opened")
            self.shown = self.name
        else:
            canvas.create_text(width // 2, height // 2, text="Loading…", fill=MUTED, font=self.font)
        wanted = [self._view_job(playlist[i]) for i in (position, position + 1, position - 1)
                  if 0 <= i < len(playlist)]
        self.loader.request("view", [j for j in wanted if j not in self.views])
        for button, x, text, enabled in (
                (self.prev_button, self.px(36), "‹", position > 0),
                (self.next_button, width - self.px(36), "›", position < len(playlist) - 1)):
            button.set(text, SURFACE, RAISED, TEXT if enabled else GREY, enabled)
            canvas.create_window(x, height // 2, window=button)
        self._draw_buttons()

    # ---- grid
    def _layout(self):
        """Columns, cell width, cell height, side margin."""
        width = max(1, self.gallery.winfo_width())
        cell_w, cell_h = self.px(196), self.px(212)
        columns = max(1, (width - self.px(16)) // cell_w)
        return columns, cell_w, cell_h, max(0, (width - columns * cell_w) // 2)

    def _content_height(self):
        columns, _, cell_h, _ = self._layout()
        rows = (len(self.lib.names) + columns - 1) // columns
        return rows * cell_h + self.px(16)

    def _scroll_to(self, offset):
        limit = max(0, self._content_height() - self.gallery.winfo_height())
        self.offset = int(max(0, min(offset, limit)))
        self._draw_grid()
        self._poll()

    def _scroll_command(self, action, value, unit=None):
        if action == "moveto":
            self._scroll_to(float(value) * self._content_height())
        else:
            step = self.gallery.winfo_height() if unit == "pages" else self.px(60)
            self._scroll_to(self.offset + int(value) * step)

    def _reveal(self):
        columns, _, cell_h, _ = self._layout()
        top = self.index // columns * cell_h
        view = self.gallery.winfo_height()
        if top < self.offset:
            self.offset = top
        elif top + cell_h + self.px(16) > self.offset + view:
            self.offset = max(0, top + cell_h + self.px(16) - view)

    def _grid_click(self, event):
        columns, cell_w, cell_h, margin = self._layout()
        column = (event.x - margin) // cell_w
        row = (event.y + self.offset - self.px(8)) // cell_h
        index = row * columns + column
        if 0 <= column < columns and 0 <= index < len(self.lib.names):
            self.index = index
            self.show_tab("select")

    def _fit(self, text, width):
        if self._measure.measure(text) <= width:
            return text
        while text and self._measure.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _draw_grid(self):
        canvas, px = self.gallery, self.px
        canvas.delete("all")
        columns, cell_w, cell_h, margin = self._layout()
        view = canvas.winfo_height()
        total_height = max(1, self._content_height())
        self.offset = max(0, min(self.offset, total_height - view))
        first = max(0, (self.offset // cell_h) * columns)
        last = min(len(self.lib.names), ((self.offset + view) // cell_h + 1) * columns)
        card_w, card_h = cell_w - px(12), cell_h - px(12)
        thumb_w, thumb_h = card_w - px(16), px(128)
        jobs = []
        for i in range(first, last):
            name = self.lib.names[i]
            x = margin + (i % columns) * cell_w + px(6)
            y = i // columns * cell_h + px(14) - self.offset
            center = x + card_w // 2
            current = i == self.index
            canvas.create_image(x, y, anchor="nw",
                                image=rounded(card_w, card_h, px(10), SURFACE, BG,
                                              BLUE if current else None, px(2) if current else 0))
            job = (os.path.join(self.lib.source, name), thumb_w, thumb_h)
            if job not in self.thumbs:
                jobs.append(job)
                canvas.create_text(center, y + px(8) + thumb_h // 2, text="…", fill=MUTED, font=self.bold)
            elif self.thumbs[job]:
                self.thumbs.move_to_end(job)
                canvas.create_image(center, y + px(8) + thumb_h // 2, image=self.thumbs[job])
            else:
                canvas.create_text(center, y + px(8) + thumb_h // 2, text="No preview",
                                   fill=MUTED, font=self.small)
            canvas.create_text(center, y + thumb_h + px(22), text=self._fit(name, thumb_w),
                               fill=TEXT, font=self.font)
            selected = self.lib.is_selected(name)
            pill_w, pill_h = px(108), px(22)
            canvas.create_image(center, y + thumb_h + px(48),
                                image=rounded(pill_w, pill_h, pill_h // 2,
                                              GREEN if selected else GREY, SURFACE))
            canvas.create_text(center, y + thumb_h + px(48), font=self.small,
                               text="Selected" if selected else "Not selected",
                               fill="#ffffff" if selected else "#c3c9d5")
        self.loader.request("thumb", jobs)
        self.scrollbar.set(self.offset / total_height, min(1, (self.offset + view) / total_height))

    # ---- background results
    def _resized(self, event):
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(80, self.redraw)

    def _poll(self):
        """Collect decoded images. Only runs while there is work, so idle CPU is zero."""
        if not self._polling and self.loader.busy():
            self._polling = True
            self.root.after(15, self._collect)

    def _collect(self):
        self._polling = False
        view_arrived = thumb_arrived = False
        while not self.loader.results.empty():
            kind, job, image = self.loader.results.get()
            photo = ImageTk.PhotoImage(image) if image else None
            if kind == "view":
                self.views.put(job, photo)
                view_arrived |= bool(self.name) and job == self._view_job(self._current())
            else:
                self.thumbs.put(job, photo)
                thumb_arrived = True
        if view_arrived and self.tab in ("select", "review") and self.shown != self.name:
            self._draw_viewer()
        if thumb_arrived and self.tab == "grid":
            self._draw_grid()
        self._poll()


def dark_title_bar(root):
    try:
        root.update_idletasks()
        handle = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(value), 4)
    except (AttributeError, OSError):
        pass


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp on scaled displays
    except (AttributeError, OSError):
        pass
    source, dest = load_settings()
    if len(sys.argv) > 2:
        source, dest = sys.argv[1], sys.argv[2]
    root = tk.Tk()
    root.withdraw()
    App(root, source, dest)
    dark_title_bar(root)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()

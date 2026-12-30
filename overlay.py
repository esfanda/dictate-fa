"""The small card at the bottom of the screen while dictating. It never takes focus.

Text is drawn by Windows itself (GDI), so Persian letters, right-to-left order and
line breaks are right; the waveform is drawn with Pillow so its edges are smooth.

    python overlay.py          show a sample of every state for a few seconds
"""
from __future__ import annotations

import ctypes
import math
import time
from collections import deque
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk

BG = (22, 22, 22)
FG = (245, 245, 245)
SOFT = (208, 208, 208)
MUTED = (140, 140, 140)
FAINT = (105, 105, 105)
ACCENT = (232, 98, 44)
IDLE = (70, 70, 70)
FONT = "Vazirmatn"          # loaded from the fonts folder, for this program only
FONTS_DIR = Path(__file__).resolve().parent / "fonts"

WIDTH = 460                 # logical pixels, scaled by the screen's zoom
PAD = 20
BARS = 53
SITE = "erfandigital.com"
BOTTOM = 84                 # distance from the bottom of the screen

user32 = ctypes.WinDLL("user32")
gdi32 = ctypes.WinDLL("gdi32")
DT_CENTER, DT_RIGHT, DT_WORDBREAK, DT_CALCRECT, DT_NOPREFIX, DT_RTL = 0x1, 0x2, 0x10, 0x400, 0x800, 0x20000
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = -20, 0x80, 0x08000000
HWND_TOPMOST, SWP_NOACTIVATE, SW_HIDE, SW_SHOWNOACTIVATE = -1, 0x10, 0, 4
FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, args


_H = ctypes.c_void_p
_sig(gdi32.CreateCompatibleDC, _H, _H)
_sig(gdi32.DeleteDC, wintypes.BOOL, _H)
_sig(gdi32.SelectObject, _H, _H, _H)
_sig(gdi32.DeleteObject, wintypes.BOOL, _H)
_sig(gdi32.CreateDIBSection, _H, _H, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), _H, wintypes.DWORD)
_sig(gdi32.CreateFontW, _H, *([ctypes.c_int] * 5), *([wintypes.DWORD] * 8), wintypes.LPCWSTR)
_sig(gdi32.AddFontResourceExW, ctypes.c_int, wintypes.LPCWSTR, wintypes.DWORD, _H)
_sig(gdi32.SetTextColor, wintypes.DWORD, _H, wintypes.DWORD)
_sig(gdi32.SetBkMode, ctypes.c_int, _H, ctypes.c_int)
_sig(user32.DrawTextW, ctypes.c_int, _H, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT)
_sig(user32.GetWindowLongPtrW, ctypes.c_ssize_t, _H, ctypes.c_int)
_sig(user32.SetWindowLongPtrW, ctypes.c_ssize_t, _H, ctypes.c_int, ctypes.c_ssize_t)
_sig(user32.SetWindowPos, wintypes.BOOL, _H, _H, *([ctypes.c_int] * 4), wintypes.UINT)
_sig(user32.ShowWindow, wintypes.BOOL, _H, ctypes.c_int)


def make_dpi_aware() -> None:
    """Call before the first window: without it Windows stretches the card and blurs it."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


class TextPainter:
    def __init__(self):
        for file in FONTS_DIR.glob("*.ttf"):
            gdi32.AddFontResourceExW(str(file), 0x10, None)     # FR_PRIVATE
        self.dc = gdi32.CreateCompatibleDC(None)
        self.fonts: dict[tuple[int, int], int] = {}
        gdi32.SetBkMode(self.dc, 1)

    def _use(self, size: int, weight: int) -> None:
        key = (size, weight)
        if key not in self.fonts:
            self.fonts[key] = gdi32.CreateFontW(-size, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, FONT)
        gdi32.SelectObject(self.dc, self.fonts[key])

    def height(self, text: str, size: int, weight: int, width: int) -> int:
        self._use(size, weight)
        rect = wintypes.RECT(0, 0, width, 0)
        user32.DrawTextW(self.dc, text, -1, ctypes.byref(rect),
                         DT_RIGHT | DT_WORDBREAK | DT_NOPREFIX | DT_RTL | DT_CALCRECT)
        return rect.bottom

    def image(self, text: str, size: int, weight: int, color, width: int, height: int, flags: int) -> Image.Image:
        head = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(self.dc, bmp)
        try:
            back = bytes((BG[2], BG[1], BG[0], 0)) * (width * height)
            ctypes.memmove(bits, back, len(back))
            self._use(size, weight)
            gdi32.SetTextColor(self.dc, color[0] | color[1] << 8 | color[2] << 16)
            rect = wintypes.RECT(0, 0, width, height)
            user32.DrawTextW(self.dc, text, -1, ctypes.byref(rect), flags | DT_NOPREFIX)
            gdi32.GdiFlush()
            return Image.frombuffer("RGB", (width, height), ctypes.string_at(bits, len(back)), "raw", "BGRX", 0, 1)
        finally:
            gdi32.SelectObject(self.dc, old)
            gdi32.DeleteObject(bmp)


class Overlay:
    def __init__(self, root):
        import tkinter as tk
        self.root = root
        self.visible = False
        self.hide_after = None
        self.scale = root.winfo_fpixels("1i") / 96
        self.paint = TextPainter()
        self.levels: deque = deque([0.0] * BARS, maxlen=BARS)
        self.ticks = 0
        self._cache: dict = {}
        self._geometry = None
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.geometry("1x1+-32000+-32000")
        root.deiconify()
        root.update()
        self.hwnd = int(root.wm_frame(), 16)
        style = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        self._round_corners()
        root.withdraw()
        self.label = tk.Label(root, bd=0, highlightthickness=0, bg="#161616")
        self.label.pack()

    def _round_corners(self) -> None:
        """Windows 11 rounds the card and draws its thin border and shadow; older versions ignore it."""
        try:
            dwm = ctypes.windll.dwmapi
            for attribute, value in ((33, 2), (34, 0x3A3A3A)):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(ctypes.c_void_p(self.hwnd), attribute, ctypes.byref(v), 4)
        except (AttributeError, OSError):
            pass

    # -- drawing --

    def _px(self, n: float) -> int:
        return round(n * self.scale)

    def _text(self, slot: str, text: str, size: float, weight: int, color, width: int, height: int, flags: int):
        """Text pictures are kept per slot: only the changed one is drawn again on a refresh."""
        key = (text, size, weight, color, width, height, flags)
        if self._cache.get(slot, (None,))[0] != key:
            self._cache[slot] = (key, self.paint.image(text, self._px(size), weight, color, width, height, flags))
        return self._cache[slot][1]

    def last_lines(self, text: str, size: int, width: int, room: int) -> str:
        """The end of the text that fits the given height, starting at a whole word."""
        if self.paint.height(text, size, 400, width) <= room:
            return text
        words = text.split()[-40:]
        while len(words) > 1:
            words.pop(0)
            shown = "… " + " ".join(words)
            if self.paint.height(shown, size, 400, width) <= room:
                return shown
        return words[-1] if words else ""

    def _wave(self, width: int, height: int) -> Image.Image:
        k = 3
        img = Image.new("RGB", (width * k, height * k), BG)
        draw = ImageDraw.Draw(img)
        step = width * k / BARS
        thick = step * 0.5
        for i, level in enumerate(self.levels):
            # speech sits around 0.02 to 0.2; the root spreads quiet speech over the height
            size = max(thick, min(1.0, math.sqrt(level * 6)) * height * k)
            x = i * step + (step - thick) / 2
            y = (height * k - size) / 2
            draw.rounded_rectangle((x, y, x + thick, y + size), thick / 2, fill=ACCENT if level > 0.004 else IDLE)
        return img.resize((width, height), Image.LANCZOS)

    def _dot(self, size: int) -> Image.Image:
        glow = 0.55 + 0.45 * math.sin(time.monotonic() * 4)
        color = tuple(round(b + (a - b) * glow) for a, b in zip(ACCENT, BG))
        img = Image.new("RGB", (size * 4, size * 4), BG)
        ImageDraw.Draw(img).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=color)
        return img.resize((size, size), Image.LANCZOS)

    def _recording_card(self, title: str, partial: str, level: float, seconds: float, hint: str) -> Image.Image:
        p = self._px
        w, pad = p(WIDTH), p(PAD)
        inner = w - 2 * pad
        self.ticks += 1
        if self.ticks % 2:
            self.levels.append(level)
        line = p(27)
        top, wave, room = p(28), p(34), self.paint.height("آ\nآ", p(15), 400, inner)
        h = pad + top + p(10) + wave + p(12) + room + p(8) + p(20) + p(14)
        img = Image.new("RGB", (w, h), BG)
        dot = p(9)
        img.paste(self._dot(dot), (w - pad - dot, pad + (line - dot) // 2))
        img.paste(self._text("title", title, 16, 700, FG, inner // 2, top, DT_RIGHT | DT_RTL),
                  (w - pad - dot - p(9) - inner // 2, pad))
        clock = f"{int(seconds) // 60}:{int(seconds) % 60:02d}".translate(FA_DIGITS)
        img.paste(self._text("clock", clock, 15, 400, MUTED, p(80), top, 0), (pad, pad))
        y = pad + top + p(10)
        img.paste(self._wave(inner, wave), (pad, y))
        y += wave + p(12)
        shown = self.last_lines(partial, p(15), inner, room) if partial else ""
        img.paste(self._text("partial", shown, 15, 400, SOFT, inner, room, DT_RIGHT | DT_RTL | DT_WORDBREAK), (pad, y))
        y += room + p(8)
        half = inner // 2
        img.paste(self._text("hint", hint, 12, 400, MUTED, half, p(20), DT_RIGHT | DT_RTL), (w - pad - half, y))
        img.paste(self._text("site", SITE, 11, 400, FAINT, half, p(20), 0), (pad, y + p(1)))
        return img

    def _message_card(self, text: str) -> Image.Image:
        p = self._px
        w, pad = p(WIDTH), p(PAD)
        inner = w - 2 * pad
        h = self.paint.height(text, p(16), 400, inner)
        img = Image.new("RGB", (w, h + 2 * p(16)), BG)
        img.paste(self._text("message", text, 16, 400, FG, inner, h, DT_CENTER | DT_RTL | DT_WORDBREAK), (pad, p(16)))
        return img

    # -- window --

    def _place(self, img: Image.Image) -> None:
        self.photo = ImageTk.PhotoImage(img)
        self.label.config(image=self.photo)
        w, h = img.size
        x = (self.root.winfo_screenwidth() - w) // 2
        y = self.root.winfo_screenheight() - h - self._px(BOTTOM)
        if self._geometry != (x, y, w, h):
            self._geometry = (x, y, w, h)
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.update_idletasks()
        # Tk considers the toplevel withdrawn and does not move it: place the real window here
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE)
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True

    def recording(self, title: str, partial: str, level: float, seconds: float, hint: str) -> None:
        self._cancel_hide()
        self._place(self._recording_card(title, partial, level, seconds, hint))

    def reset_wave(self) -> None:
        self.levels.extend([0.0] * BARS)

    def show(self, text: str) -> None:
        self._cancel_hide()
        self._place(self._message_card(text))

    def message(self, text: str, seconds: float) -> None:
        self.show(text)
        self.hide_after = self.root.after(int(seconds * 1000), self.hide)

    def hide(self) -> None:
        self._cancel_hide()
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False

    def _cancel_hide(self) -> None:
        if self.hide_after is not None:
            self.root.after_cancel(self.hide_after)
            self.hide_after = None


def demo() -> None:
    import random
    import tkinter as tk
    from PIL import ImageGrab
    import os
    make_dpi_aware()
    root = tk.Tk()
    card = Overlay(root)
    text = ("سلام، این یک متن نمونه است تا کارت دیکته را ببینیم. وسط جمله اسم VS Code و Claude هم می‌آید، "
            "و متن آن‌قدر بلند است که دو خط آخرش بماند.")
    out = os.environ.get("OVERLAY_SHOT")
    started = time.monotonic()
    for i in range(90):
        t = time.perf_counter()
        card.recording("گوش می‌دهم", text[:i * 3], abs(math.sin(i / 7)) * random.uniform(0.02, 0.12), 12 + i * 0.03,
                       "F9 تمام  ·  Esc لغو")
        root.update()
        spent = time.perf_counter() - t
        time.sleep(max(0, 0.03 - spent))
    print(f"last refresh {spent * 1000:.1f} ms, {time.monotonic() - started:.1f} s")

    def shot(name):
        if out:
            x, y, w, h = card._geometry
            time.sleep(0.2)
            ImageGrab.grab((x - 30, y - 30, x + w + 30, y + h + 30)).save(f"{out}-{name}.png")
    shot("recording")
    card.show("متن روی کلیپ‌بورد است؛ Ctrl+V بزنید")
    root.update()
    shot("message")
    time.sleep(0.5)
    root.destroy()


if __name__ == "__main__":
    demo()

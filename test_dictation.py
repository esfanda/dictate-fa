"""Tests for the dictation tool.

  python -m unittest test_dictation        the word corrections
  set DICTATION_GUI_TEST=1                 also paste and typing into a test window
                                           (it takes focus while it runs)
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import ctypes
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import dictation  # noqa: E402
from questions import mark_questions  # noqa: E402

ZWNJ = "\u200c"


class CorrectionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "corrections.json"

    def tearDown(self):
        self.tmp.cleanup()

    def rules(self, mapping: dict, bump: int = 0):
        import json
        self.path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        if bump:
            t = self.path.stat().st_mtime + bump
            os.utime(self.path, (t, t))
        return dictation.Corrections(self.path)

    def test_seed_file_loads_and_fixes_the_seed_words(self):
        c = dictation.Corrections(dictation.DEFAULT_CORRECTIONS)
        self.assertEqual(c.apply("من ویسپر فلو دارم"), "من Wispr Flow دارم")
        self.assertEqual(c.apply("پینترس"), "Pinterest")
        self.assertEqual(c.apply("گردینت"), "gradient")
        self.assertEqual(c.apply("بک" + ZWNJ + "گراند"), "background")

    def test_whole_word_only(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("تویتر"), "تویتر")          # longer word, not replaced
        self.assertEqual(c.apply("دوتویت"), "دوتویت")        # attached on the left
        self.assertEqual(c.apply("تویت"), "توییت")
        self.assertEqual(c.apply("یک تویت، دو تویت."), "یک توییت، دو توییت.")

    def test_digits_count_as_word_characters(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("تویت۲"), "تویت۲")
        self.assertEqual(c.apply("تویت2"), "تویت2")

    def test_attached_zwnj_suffix_is_kept(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("تویت" + ZWNJ + "ها"), "توییت" + ZWNJ + "ها")
        self.assertEqual(c.apply("تویت" + ZWNJ + " ها"), "تویت" + ZWNJ + " ها")  # ZWNJ before a space: no match

    def test_zwnj_inside_a_word_does_not_split_it(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("نیم" + ZWNJ + "تویت"), "نیم" + ZWNJ + "تویت")

    def test_longest_key_wins(self):
        c = self.rules({"ویسپر": "X", "ویسپر فلو": "Wispr Flow"})
        self.assertEqual(c.apply("ویسپر فلو"), "Wispr Flow")
        self.assertEqual(c.apply("ویسپر"), "X")

    def test_no_cascade_through_replacements(self):
        c = self.rules({"تویت": "توییت", "توییت": "X"})
        self.assertEqual(c.apply("تویت"), "توییت")

    def test_zwnj_in_key_must_match_exactly(self):
        c = self.rules({"بک" + ZWNJ + "گراند": "background"})
        self.assertEqual(c.apply("بک گراند"), "بک گراند")
        self.assertEqual(c.apply("بک" + ZWNJ + "گراندی"), "بک" + ZWNJ + "گراندی")

    def test_reloads_when_the_file_changes(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("تویت"), "توییت")
        import json
        self.path.write_text(json.dumps({"تویت": "X"}, ensure_ascii=False), encoding="utf-8")
        t = self.path.stat().st_mtime + 5
        os.utime(self.path, (t, t))
        self.assertEqual(c.apply("تویت"), "X")

    def test_broken_file_keeps_the_last_good_rules(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply("تویت"), "توییت")
        self.path.write_text("{ not json", encoding="utf-8")
        t = self.path.stat().st_mtime + 5
        os.utime(self.path, (t, t))
        self.assertEqual(c.apply("تویت"), "توییت")

    def test_empty_text(self):
        c = self.rules({"تویت": "توییت"})
        self.assertEqual(c.apply(""), "")


WM_COMMAND = 0x0111
WM_PASTE = 0x0302
CMD_PASTE = 1001
EDIT_ID = 100
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_BORDER = 0x00800000
ES_MULTILINE = 0x0004
ES_AUTOVSCROLL = 0x0040
FCONTROL = 0x08
FVIRTKEY = 0x01
PM_REMOVE = 0x0001


class _ACCEL(ctypes.Structure):
    _fields_ = [("fVirt", ctypes.c_ubyte), ("key", ctypes.c_ushort), ("cmd", ctypes.c_ushort)]


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", _WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", ctypes.c_void_p)]


class _EditWindow:
    """A window that pastes the way ordinary Windows apps do: Ctrl+V is an accelerator, matched
    by virtual key, so it works on any keyboard layout (Tk matches the letter, which fails on
    a Persian layout). The accelerator sends WM_PASTE to a child EDIT control."""

    def __init__(self):
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32")
        u = self.u
        vp = ctypes.c_void_p
        u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u.RegisterClassExW.restype = ctypes.c_ushort
        u.DefWindowProcW.argtypes = [vp, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      vp, vp, vp, vp]
        u.CreateWindowExW.restype = vp
        u.CreateAcceleratorTableW.argtypes = [ctypes.POINTER(_ACCEL), ctypes.c_int]
        u.CreateAcceleratorTableW.restype = vp
        u.SendMessageW.argtypes = [vp, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.PeekMessageW.argtypes = [ctypes.POINTER(dictation.MSG), vp, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        u.PeekMessageW.restype = ctypes.c_int
        u.TranslateAcceleratorW.argtypes = [vp, vp, ctypes.POINTER(dictation.MSG)]
        u.TranslateAcceleratorW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(dictation.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(dictation.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.GetWindowTextW.argtypes = [vp, ctypes.c_wchar_p, ctypes.c_int]
        u.GetWindowTextLengthW.argtypes = [vp]
        u.GetForegroundWindow.restype = vp
        u.DestroyWindow.argtypes = [vp]
        k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k.GetModuleHandleW.restype = vp

        def proc(hwnd, msg, wp, lp):
            if msg == WM_COMMAND and (wp & 0xFFFF) == CMD_PASTE:
                u.SendMessageW(self.edit, WM_PASTE, 0, 0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = _WNDPROC(proc)     # keep a reference: Windows calls it later
        hinst = k.GetModuleHandleW(None)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "DictationTestWindow"
        u.RegisterClassExW(ctypes.byref(wc))          # a repeat registration just fails; harmless
        self.hwnd = u.CreateWindowExW(0, "DictationTestWindow", "dictation test", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                                      100, 100, 640, 320, None, None, hinst, None)
        self.edit = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_MULTILINE | ES_AUTOVSCROLL,
                                      8, 8, 600, 240, self.hwnd, ctypes.c_void_p(EDIT_ID), hinst, None)
        accel = (_ACCEL * 1)(_ACCEL(FCONTROL | FVIRTKEY, ord("V"), CMD_PASTE))
        self.accel = u.CreateAcceleratorTableW(accel, 1)
        self._accel_keep = accel
        u.SetForegroundWindow.argtypes = [vp]
        u.SetFocus.argtypes = [vp]
        u.SetForegroundWindow(self.hwnd)
        u.SetFocus(self.edit)
        self.pump(0.5)

    def is_foreground(self) -> bool:
        return self.u.GetForegroundWindow() == self.hwnd

    def pump(self, seconds: float) -> None:
        msg = dictation.MSG()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while self.u.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if not self.u.TranslateAcceleratorW(self.hwnd, self.accel, ctypes.byref(msg)):
                    self.u.TranslateMessage(ctypes.byref(msg))
                    self.u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.01)

    def text(self) -> str:
        n = self.u.GetWindowTextLengthW(self.edit)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(self.edit, buf, n + 1)
        return buf.value

    def close(self) -> None:
        self.u.DestroyWindow(self.hwnd)


def _clipboard_text() -> str | None:
    if not dictation._open_clipboard(0.5):
        raise AssertionError("clipboard could not be opened")
    try:
        return dictation._read_clipboard_text()
    finally:
        dictation.user32.CloseClipboard()


@unittest.skipUnless(os.environ.get("DICTATION_GUI_TEST") == "1", "set DICTATION_GUI_TEST=1 to run")
class PasteTests(unittest.TestCase):
    SENTENCE = "سلام، این یک متن آزمایشی فارسی است؛ نیم" + ZWNJ + "فاصله‌ها هم درست می" + ZWNJ + "مانند."
    TYPED = "تست تایپ یونیکد: " + "ویسپر فلو" + " " + "۱۲۳"

    def test_paste_and_restore_clipboard(self):
        win = _EditWindow()
        try:
            if not win.is_foreground():
                self.skipTest("test window did not come to the front; nothing was sent")
            dictation._open_clipboard(0.5)
            try:
                dictation._write_clipboard_text("OLD CLIPBOARD TEXT", 0)
            finally:
                dictation.user32.CloseClipboard()
            method, ok = dictation.Deliverer().deliver(self.SENTENCE)
            win.pump(1.5)
            got = win.text()
            self.assertEqual(method, "paste")
            self.assertTrue(ok)
            self.assertEqual(got, self.SENTENCE)
            self.assertEqual(_clipboard_text(), "OLD CLIPBOARD TEXT")
        finally:
            win.close()
        print(f"\npaste: method={method} ok={ok} text_matches={got == self.SENTENCE}")

    def test_unicode_typing_path(self):
        win = _EditWindow()
        try:
            if not win.is_foreground():
                self.skipTest("test window did not come to the front; nothing was typed")
            ok = dictation.type_text(self.TYPED)
            win.pump(1.0)
            got = win.text()
            self.assertTrue(ok)
            self.assertEqual(got, self.TYPED)
        finally:
            win.close()
        print(f"\ntyping: sent_ok={ok} text_matches={got == self.TYPED}")


class QuestionTests(unittest.TestCase):
    def test_questions_get_the_mark(self):
        for said in ("آیا این درست کار می‌کنه.", "چرا این کار رو کردی", "می‌شه اینو برام بفرستی.",
                     "این فایل رو فرستادی یا نه.", "مگه قرار نبود فردا باشه."):
            self.assertEqual(mark_questions(said), said.rstrip(".") + "؟")

    def test_statements_are_left_alone(self):
        for said in ("نمی‌دونم چرا کار نمی‌کنه.", "بگو چه کار کنم.", "چند تا فایل فرستادم.",
                     "هر چی گفتم بنویس.", "فردا میام.", "چه خوب!", ""):
            self.assertEqual(mark_questions(said), said)

    def test_only_the_question_in_a_longer_text_changes(self):
        self.assertEqual(mark_questions("سلام. چرا نیومدی. منتظرت بودم."), "سلام. چرا نیومدی؟ منتظرت بودم.")

    def test_unfinished_line_of_a_long_file_is_left_alone(self):
        self.assertEqual(mark_questions("چرا این کار", open_end=False), "چرا این کار")


if __name__ == "__main__":
    unittest.main(verbosity=2)

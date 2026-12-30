"""Offline push-to-talk Persian dictation for Windows.

F9 starts recording, F9 again stops it and the text is pasted where the cursor is.
Esc cancels a recording. Speech is recognised locally by tinyasr (WASM) through
engine.mjs, a Node child process. Nothing goes over the network at runtime.

Usage:
  python dictation.py                 run the app (single instance)
  python dictation.py --quit          stop a running instance
  python dictation.py --file x.wav    print the corrected transcript of a file
  python dictation.py --file x.wav --stream   same, through the streaming session path
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import json
import logging
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np

from apphome import FROZEN, HOME
from questions import mark_questions

HERE = HOME
APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "dictate-fa"
MODELS_DIR = HERE / "models" if FROZEN else APP_DIR / "models"   # the installer puts them next to the .exe
HISTORY_PATH = APP_DIR / "history.jsonl"
LOG_PATH = APP_DIR / "dictation.log"
DEFAULT_CORRECTIONS = HERE / "corrections.json"
CORRECTIONS_PATH = APP_DIR / "corrections.json"     # your own copy: edit this one, updates never touch it
ENGINE_PATH = HERE / "engine.mjs"
MODEL_FILES = ("shenava16.tzf", "silero_vad.onnx")
WASM_FILES = ("tinyasr-relaxed.wasm", "tinyasr.wasm")

RATE = 16000
BLOCK = 1600            # 0.1 s per block pushed to the engine
TAIL_SILENCE = 4800     # 0.3 s of silence after the last audio
MAX_SECONDS = 600       # recording stops by itself after 10 minutes

SINGLE_MUTEX = "Local\\dictate-fa-single"
QUIT_EVENT = "Local\\dictate-fa-quit"

# ---- Win32 constants ----
WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_APP_HOTKEY_CMD = WM_APP + 1
WM_QUIT = 0x0012
MOD_NOREPEAT = 0x4000
VK_F9 = 0x78
VK_ESCAPE = 0x1B
HOTKEY_F9 = 1
HOTKEY_ESC = 2
ERROR_ALREADY_EXISTS = 183
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
CF_TEXT = 1
CF_OEMTEXT = 7
CF_UNICODETEXT = 13
CF_LOCALE = 16
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D
VK_V = 0x56
VK_LWIN = 0x5B
VK_RWIN = 0x5C
EVENT_MODIFY_STATE = 0x0002
CREATE_NO_WINDOW = 0x08000000
TEXT_FORMATS = {CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT}
# standard formats that mean the clipboard holds an image or files, never text
NON_TEXT_FORMATS = {2, 3, 8, 9, 14, 15, 17}   # bitmap, metafile, DIB, palette, enhmetafile, hdrop, DIBV5

# ---- Persian UI strings ----
TXT_LISTENING = "گوش می‌دهم"
TXT_HINT = "F9 تمام  ·  Esc لغو"
TXT_WRITING = "دارم می‌نویسم…"
TXT_NOTHING = "چیزی نشنیدم"
TXT_CLIPBOARD = "متن روی کلیپ‌بورد است؛ Ctrl+V بزنید"
TXT_F9_TAKEN = "کلید F9 در اختیار برنامه‌ی دیگری است"
TXT_MIC = "میکروفون باز نشد"
TXT_ENGINE = "موتور گفتار بالا نیامد؛ لاگ را ببینید"
TXT_NO_ANSWER = "موتور جواب نداد؛ لاگ را ببینید"

log = logging.getLogger("dictation")


def ensure_corrections() -> None:
    if not CORRECTIONS_PATH.exists():
        CORRECTIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DEFAULT_CORRECTIONS, CORRECTIONS_PATH)


def setup_logging() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


# ---- ctypes signatures (64-bit handles everywhere) ----
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
HANDLE = ctypes.c_void_p
UINT = wintypes.UINT
DWORD = wintypes.DWORD
BOOL = wintypes.BOOL


def _sig(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HANDLE), ("message", UINT), ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t), ("time", DWORD),
        ("pt_x", wintypes.LONG), ("pt_y", wintypes.LONG),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", DWORD),
                ("dwFlags", DWORD), ("time", DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", DWORD), ("u", _INPUTUNION)]


_sig(kernel32.CreateMutexW, HANDLE, HANDLE, BOOL, wintypes.LPCWSTR)
_sig(kernel32.CreateEventW, HANDLE, HANDLE, BOOL, BOOL, wintypes.LPCWSTR)
_sig(kernel32.OpenEventW, HANDLE, DWORD, BOOL, wintypes.LPCWSTR)
_sig(kernel32.SetEvent, BOOL, HANDLE)
_sig(kernel32.WaitForSingleObject, DWORD, HANDLE, DWORD)
_sig(kernel32.CloseHandle, BOOL, HANDLE)
_sig(kernel32.GetCurrentThreadId, DWORD)
_sig(kernel32.GlobalAlloc, HANDLE, UINT, ctypes.c_size_t)
_sig(kernel32.GlobalLock, HANDLE, HANDLE)
_sig(kernel32.GlobalUnlock, BOOL, HANDLE)
_sig(kernel32.GlobalFree, HANDLE, HANDLE)
_sig(user32.RegisterHotKey, BOOL, HANDLE, ctypes.c_int, UINT, UINT)
_sig(user32.UnregisterHotKey, BOOL, HANDLE, ctypes.c_int)
_sig(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(MSG), HANDLE, UINT, UINT)
_sig(user32.PostThreadMessageW, BOOL, DWORD, UINT, ctypes.c_size_t, ctypes.c_ssize_t)
_sig(user32.OpenClipboard, BOOL, HANDLE)
_sig(user32.CloseClipboard, BOOL)
_sig(user32.EmptyClipboard, BOOL)
_sig(user32.GetClipboardData, HANDLE, UINT)
_sig(user32.SetClipboardData, HANDLE, UINT, HANDLE)
_sig(user32.EnumClipboardFormats, UINT, UINT)
_sig(user32.IsClipboardFormatAvailable, BOOL, UINT)
_sig(user32.RegisterClipboardFormatW, UINT, wintypes.LPCWSTR)
_sig(user32.GetClipboardSequenceNumber, DWORD)
_sig(user32.SendInput, UINT, UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_sig(user32.GetAsyncKeyState, ctypes.c_ushort, ctypes.c_int)
_sig(user32.ShowWindow, BOOL, HANDLE, ctypes.c_int)
_sig(user32.GetParent, HANDLE, HANDLE)
_sig(user32.GetWindowLongPtrW, ctypes.c_ssize_t, HANDLE, ctypes.c_int)
_sig(user32.SetWindowLongPtrW, ctypes.c_ssize_t, HANDLE, ctypes.c_int, ctypes.c_ssize_t)
_sig(user32.SetWindowPos, BOOL, HANDLE, HANDLE, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, UINT)

if ctypes.sizeof(ctypes.c_void_p) == 8 and ctypes.sizeof(INPUT) != 40:
    raise RuntimeError(f"INPUT struct is {ctypes.sizeof(INPUT)} bytes, expected 40 on 64-bit")


# ---- corrections ----

class Corrections:
    """Whole-word replacements from corrections.json, reloaded when the file changes.

    Word characters are Unicode letters, digits and underscore, plus ZWNJ (U+200C).
    A ZWNJ followed by a letter is an attached suffix (تویت‌ها) and is kept as it is.
    Longest key wins; the replacement is never replaced again.
    """

    def __init__(self, path: Path):
        self.path = path
        self.mtime = None
        self.rules: dict[str, str] = {}
        self.pattern: re.Pattern | None = None

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            if self.mtime is not None:
                log.warning("corrections.json is missing; keeping the last rules")
            return
        if mtime == self.mtime:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
                raise ValueError("expected an object of string to string")
        except (OSError, ValueError) as exc:
            log.error("corrections.json not loaded: %s", exc)
            self.mtime = mtime
            return
        self.mtime = mtime
        self.rules = {k.lower(): v for k, v in data.items() if k}
        self.pattern = compile_corrections(self.rules.keys())
        log.info("corrections loaded: %d rules", len(self.rules))

    def apply(self, text: str) -> str:
        self._reload()
        if not self.pattern or not text:
            return text
        return self.pattern.sub(lambda m: self.rules[m.group(0).lower()], text)


def compile_corrections(keys) -> re.Pattern:
    ordered = sorted((k for k in keys if k), key=len, reverse=True)
    left = r"(?<![\w\u200c])"
    right = r"(?!\w)(?:(?!\u200c)|(?=\u200c\w))"
    body = "|".join(re.escape(k) for k in ordered)
    return re.compile(left + "(?:" + body + ")" + right, re.IGNORECASE)


def f32_bytes(samples) -> bytes:
    return np.ascontiguousarray(samples, dtype="<f4").tobytes()


# ---- speech engine (Node child, owned by one thread) ----

def node_exe() -> str:
    """The bundled node.exe (installed app), else Node.js on PATH, else the default install folder."""
    bundled = HERE / "node.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("node") or r"C:\Program Files\nodejs\node.exe"


class Engine(threading.Thread):
    """Owns the Node process. All engine I/O happens on this thread.

    Commands (put on self.cmds):
      ("start",)                 open a streaming session
      ("audio", block)           push float32 samples into the session
      ("stop", full, tail, dur)  push tail silence, finish; retry with the whole recording if needed
      ("cancel",)                drop the session
      ("quit",)                  close the engine and exit the thread
    Results go to the UI queue as ("partial", text), ("result", text, dur, source),
    ("start_failed", message), ("error", message).
    """

    def __init__(self, ui: queue.Queue):
        super().__init__(name="engine", daemon=True)
        self.ui = ui
        self.cmds: queue.Queue = queue.Queue()
        self.inq: queue.Queue = queue.Queue()   # (process, message or None on EOF)
        self.proc: subprocess.Popen | None = None
        self.alive = False
        self.ready_flag = False
        self.session_active = False
        self.session_lost = False

    def run(self) -> None:
        self._ensure()
        while True:
            self._drain()
            try:
                cmd = self.cmds.get(timeout=0.03)
            except queue.Empty:
                continue
            if cmd[0] == "quit":
                self._shutdown()
                return
            try:
                getattr(self, "_do_" + cmd[0])(*cmd[1:])
            except Exception:
                log.exception("engine command %s failed", cmd[0])
                if cmd[0] in ("stop", "file"):      # always answer, or the app stays in "finishing"
                    self.session_active = False
                    self.ui.put(("result", "", 0.0, "failed"))

    # -- process lifecycle --

    def _ensure(self) -> bool:
        if self.alive:
            return True
        return self._spawn()

    def _spawn(self) -> bool:
        node = node_exe()
        try:
            self.proc = subprocess.Popen(
                [node, str(ENGINE_PATH), str(MODELS_DIR)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(APP_DIR), creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            log.error("cannot start the engine (%s): %s", node, exc)
            self.proc = None
            return False
        self.alive = True
        self.ready_flag = False
        proc = self.proc
        threading.Thread(target=self._read_stdout, args=(proc,), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and self.alive:
            self._drain()
            if self.ready_flag:
                log.info("engine ready")
                return True
            time.sleep(0.02)
        log.error("engine did not become ready")
        self._kill()
        return False

    def _read_stdout(self, proc: subprocess.Popen) -> None:
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    self.inq.put((proc, json.loads(line)))
                except ValueError:
                    log.error("engine sent a line that is not JSON")
        except (OSError, ValueError):
            pass
        self.inq.put((proc, None))

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    log.info("%s", line)
        except (OSError, ValueError):
            pass

    def _kill(self) -> None:
        proc = self.proc
        self.proc = None
        self.alive = False
        self.ready_flag = False
        if proc is not None:
            try:
                proc.stdin.close()      # close our side of the pipe before the buffer is collected
            except (OSError, ValueError):
                pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass

    def _died(self, reason: str) -> None:
        log.error("%s", reason)
        if self.session_active:
            self.session_lost = True
        self._kill()

    def _shutdown(self) -> None:
        proc = self.proc
        self.alive = False
        self.proc = None
        if proc is None:
            return
        try:
            proc.stdin.close()     # the engine exits when its stdin closes
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass

    # -- messages from the engine --

    def _drain(self) -> None:
        while True:
            try:
                proc, msg = self.inq.get_nowait()
            except queue.Empty:
                return
            self._handle(proc, msg)

    def _handle(self, proc, msg) -> None:
        if proc is not self.proc:
            return                      # output of a process that is already gone
        if msg is None:
            self._died("engine exited")
            return
        kind = msg.get("type")
        if kind == "ready":
            self.ready_flag = True
        elif kind == "partial":
            if self.session_active:
                self.ui.put(("partial", msg.get("text", "")))
        elif kind == "error":
            log.error("engine error: %s", msg.get("message", ""))
        elif kind == "final":
            log.info("stray final ignored")

    def _write(self, ftype: bytes, payload: bytes) -> bool:
        if not self.alive or self.proc is None:
            return False
        try:
            self.proc.stdin.write(struct.pack("<cI", ftype, len(payload)) + payload)
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            self._died("engine pipe closed")
            return False

    def _await_final(self, timeout: float):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.alive:
                return None
            try:
                proc, msg = self.inq.get(timeout=0.05)
            except queue.Empty:
                continue
            if proc is self.proc and msg is not None and msg.get("type") == "final":
                return msg.get("text", "")
            self._handle(proc, msg)
        log.error("engine did not finish in time")
        return None

    # -- commands --

    def _do_start(self) -> None:
        self.session_active = True
        self.session_lost = False
        if not self._ensure():
            self.session_active = False
            self.ui.put(("start_failed", TXT_ENGINE))
            return
        self._write(b"S", b"")

    def _do_audio(self, block) -> None:
        if self.session_active and self.alive and not self.session_lost:
            self._write(b"A", f32_bytes(block))

    def _do_stop(self, full, tail, duration: float) -> None:
        text = None
        if self.session_active and self.alive and not self.session_lost:
            if self._write(b"A", f32_bytes(tail)) and self._write(b"E", b""):
                text = self._await_final(max(30.0, duration * 2))
        self.session_active = False
        self.session_lost = False

        source = "stream"
        if text is None or (not text.strip() and duration > 1.0):
            source = "file"
            again = None
            if self._ensure() and self._write(b"F", f32_bytes(full)):
                again = self._await_final(max(60.0, duration * 3))
            if again is not None:
                text = again
            elif text is None:
                self.ui.put(("result", "", duration, "failed"))
                return
        self.ui.put(("result", text or "", duration, source))

    def _do_cancel(self) -> None:
        if self.session_active and self.alive:
            self._write(b"X", b"")
        self.session_active = False
        self.session_lost = False

    def _do_file(self, samples) -> None:
        """Full-file decode (CLI --file without --stream)."""
        text = None
        if self._ensure() and self._write(b"F", f32_bytes(samples)):
            text = self._await_final(max(60.0, len(samples) / RATE * 3))
        self.ui.put(("result", text or "", len(samples) / RATE, "file" if text is not None else "failed"))


# ---- global hotkeys (own thread, own message loop) ----

class Hotkeys(threading.Thread):
    def __init__(self, ui: queue.Queue):
        super().__init__(name="hotkeys", daemon=True)
        self.ui = ui
        self.tid = 0
        self.ready = threading.Event()
        self.f9_registered = False

    def run(self) -> None:
        self.tid = kernel32.GetCurrentThreadId()
        # hWnd NULL: WM_HOTKEY lands in this thread's queue, read below
        if user32.RegisterHotKey(None, HOTKEY_F9, MOD_NOREPEAT, VK_F9):
            self.f9_registered = True
        else:
            err = ctypes.get_last_error()
            reason = "another program has F9" if err == ERROR_HOTKEY_ALREADY_REGISTERED else f"Windows error {err}"
            log.error("RegisterHotKey(F9) failed: %s", reason)
            self.ui.put(("hotkey_fail", reason))
        self.ready.set()
        msg = MSG()
        while True:
            got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if got <= 0:            # WM_QUIT (0) or error (-1)
                break
            if msg.message == WM_HOTKEY:
                self.ui.put(("hotkey", "f9" if msg.wParam == HOTKEY_F9 else "esc"))
            elif msg.message == WM_APP_HOTKEY_CMD:
                if msg.wParam == 1:
                    if not user32.RegisterHotKey(None, HOTKEY_ESC, MOD_NOREPEAT, VK_ESCAPE):
                        log.error("RegisterHotKey(Esc) failed: Windows error %d", ctypes.get_last_error())
                elif msg.wParam == 2:
                    user32.UnregisterHotKey(None, HOTKEY_ESC)
        if self.f9_registered:
            user32.UnregisterHotKey(None, HOTKEY_F9)

    def esc(self, on: bool) -> None:
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_APP_HOTKEY_CMD, 1 if on else 2, 0)

    def stop(self) -> None:
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# ---- delivery: paste at the cursor, or type when the clipboard is not text ----

def _open_clipboard(timeout: float = 0.5) -> bool:
    end = time.monotonic() + timeout
    while True:
        if user32.OpenClipboard(None):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)


def _clipboard_formats() -> list[int]:
    formats, fmt = [], 0
    while True:
        fmt = user32.EnumClipboardFormats(fmt)
        if not fmt:
            return formats
        formats.append(fmt)


def _read_clipboard_text():
    handle = user32.GetClipboardData(CF_UNICODETEXT)
    if not handle:
        return None
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        return None
    try:
        return ctypes.wstring_at(ptr)
    finally:
        kernel32.GlobalUnlock(handle)


def _global_bytes(data: bytes) -> int:
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise OSError("GlobalAlloc failed")
    ptr = kernel32.GlobalLock(handle)
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(handle)
    return handle


def _write_clipboard_text(text: str, exclude_format: int) -> None:
    """Clipboard must be open. Our entry is marked so clipboard monitors skip it."""
    user32.EmptyClipboard()
    if text:
        handle = _global_bytes((text + "\0").encode("utf-16-le"))
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise OSError("SetClipboardData failed")
    if exclude_format:
        handle = _global_bytes(b"\0\0\0\0")
        if not user32.SetClipboardData(exclude_format, handle):
            kernel32.GlobalFree(handle)


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.u.ki.wVk = vk
    item.u.ki.wScan = scan
    item.u.ki.dwFlags = flags
    return item


def _send(events: list[INPUT]) -> int:
    if not events:
        return 0
    arr = (INPUT * len(events))(*events)
    return user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def _release_held_modifiers() -> None:
    events = [_key(vk, 0, KEYEVENTF_KEYUP)
              for vk in (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)
              if user32.GetAsyncKeyState(vk) & 0x8000]
    _send(events)


def type_text(text: str) -> bool:
    """Type through SendInput, one UTF-16 code unit at a time. True when every event went in."""
    units = text.encode("utf-16-le")
    events, expected = [], 0
    for i in range(0, len(units), 2):
        unit = units[i] | (units[i + 1] << 8)
        if unit in (0x0A, 0x0D):
            if unit == 0x0A:
                events += [_key(VK_RETURN), _key(VK_RETURN, 0, KEYEVENTF_KEYUP)]
                expected += 2
            continue
        events += [_key(0, unit, KEYEVENTF_UNICODE), _key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
        expected += 2
    sent = 0
    for i in range(0, len(events), 200):
        chunk = events[i:i + 200]
        sent += _send(chunk)
    return sent == expected


class Deliverer:
    def __init__(self):
        self.exclude_format = user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")

    def deliver(self, text: str) -> tuple[str, bool]:
        """Returns (method, ok). ok False means the text was left on the clipboard for Ctrl+V."""
        if not text:
            return ("none", True)
        _release_held_modifiers()
        if not _open_clipboard(0.5):
            log.warning("clipboard busy; typing instead")
            return ("type", True) if type_text(text) else self._leave_on_clipboard(text)

        old = None
        seq = 0
        try:
            formats = _clipboard_formats()
            # empty, or holds text (rich text and other companions are fine); images and files are not
            text_only = (not formats) or (
                any(f in TEXT_FORMATS for f in formats) and not any(f in NON_TEXT_FORMATS for f in formats))
            if not text_only:
                # an image or files are on the clipboard: do not touch them
                pass
            else:
                old = _read_clipboard_text() if CF_UNICODETEXT in formats else None
                _write_clipboard_text(text, self.exclude_format)
        except OSError as exc:
            log.error("clipboard write failed: %s", exc)
            text_only = False
        finally:
            user32.CloseClipboard()
        # read after CloseClipboard: the sequence number moves when the clipboard is closed
        if text_only:
            seq = user32.GetClipboardSequenceNumber()

        if not text_only:
            return ("type", True) if type_text(text) else self._leave_on_clipboard(text)

        ctrl_v = [_key(VK_CONTROL), _key(VK_V), _key(VK_V, 0, KEYEVENTF_KEYUP), _key(VK_CONTROL, 0, KEYEVENTF_KEYUP)]
        if _send(ctrl_v) != 4:
            log.error("Ctrl+V was not sent")
            return ("clipboard", False)
        threading.Timer(0.5, self._restore, args=(old, seq)).start()
        return ("paste", True)

    def _leave_on_clipboard(self, text: str) -> tuple[str, bool]:
        if _open_clipboard(0.5):
            try:
                _write_clipboard_text(text, self.exclude_format)
            except OSError:
                pass
            finally:
                user32.CloseClipboard()
        return ("clipboard", False)

    def _restore(self, old, seq: int) -> None:
        if user32.GetClipboardSequenceNumber() != seq:
            return                  # the user copied something else in the meantime
        if not _open_clipboard(0.5):
            log.warning("could not restore the clipboard")
            return
        try:
            _write_clipboard_text(old or "", 0)
        except OSError:
            log.warning("could not restore the clipboard")
        finally:
            user32.CloseClipboard()


# ---- history ----

def append_history(text: str, raw: str, duration: float, source: str) -> None:
    record = {
        "ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_s": round(duration, 2),
        "source": source,
        "text": text,
    }
    if raw.strip() != text:
        record["raw"] = raw.strip()
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(HISTORY_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---- the app ----

class App:
    def __init__(self, root):
        import sounddevice as sd
        from overlay import Overlay
        self.sd = sd
        self.root = root
        self.ui: queue.Queue = queue.Queue()
        self.engine = Engine(self.ui)
        self.hotkeys = Hotkeys(self.ui)
        self.corrections = Corrections(CORRECTIONS_PATH)
        self.deliverer = Deliverer()
        self.overlay = Overlay(root)
        self.quit_event = kernel32.CreateEventW(None, True, False, QUIT_EVENT)
        self.state = "idle"       # idle | recording | finishing
        self.stream = None
        self.rec: list[np.ndarray] = []
        self.level = 0.0
        self._partial = ""        # latest partial text from the engine
        self.started = 0.0
        self.auto_stop = None

    def start(self) -> None:
        self.engine.start()
        self.hotkeys.start()
        try:                    # the first microphone open after launch takes seconds; pay for it now
            self.sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK).close()
        except Exception:
            log.warning("microphone warm-up failed")
        self.hotkeys.ready.wait(5)
        self.root.after(30, self._tick)

    # -- main-thread loop --

    def _tick(self) -> None:
        if kernel32.WaitForSingleObject(self.quit_event, 0) == 0:
            self.quit()
            return
        while True:
            try:
                item = self.ui.get_nowait()
            except queue.Empty:
                break
            try:
                self._on_message(item)
            except Exception:
                log.exception("UI handler failed")
        if self.state == "recording":
            self._draw_recording()
        self.root.after(30, self._tick)

    def _draw_recording(self) -> None:
        self.overlay.recording(TXT_LISTENING, self._partial, self.level,
                               time.monotonic() - self.started, TXT_HINT)

    def _on_message(self, item) -> None:
        kind = item[0]
        if kind == "hotkey":
            if item[1] == "f9":
                self.toggle()
            elif item[1] == "esc" and self.state == "recording":
                self.cancel()
        elif kind == "partial":
            self._partial = item[1]
        elif kind == "result":
            self._on_result(item[1], item[2], item[3])
        elif kind == "start_failed":
            log.error("recording aborted: engine did not start")
            self._abort_recording()
            self.overlay.message(item[1], 4)
        elif kind == "error":
            self.overlay.message(TXT_ENGINE, 4)
        elif kind == "hotkey_fail":
            self.overlay.message(TXT_F9_TAKEN + " (" + item[1] + ")", 8)

    # -- recording --

    def toggle(self) -> None:
        if self.state == "idle":
            self.start_recording()
        elif self.state == "recording":
            self.stop_recording()

    def start_recording(self) -> None:
        # a headset plugged in since the last start must be seen: re-read the device list
        try:
            self.sd._terminate()
            self.sd._initialize()
        except Exception:
            log.exception("audio re-init failed; using the current device list")
        self.rec = []
        self.level = 0.0
        self._partial = ""
        self.engine.cmds.put(("start",))    # before the microphone, so the first block is never dropped
        try:
            self.stream = self.sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                              blocksize=BLOCK, callback=self._on_audio)
            self.stream.start()
        except Exception:
            log.exception("microphone did not open")
            self.stream = None
            self.engine.cmds.put(("cancel",))
            self.overlay.message(TXT_MIC, 4)
            return
        self.state = "recording"
        self.started = time.monotonic()
        self.hotkeys.esc(True)
        self.auto_stop = self.root.after(MAX_SECONDS * 1000, self._auto_stop)
        log.info("recording started")
        self.overlay.reset_wave()
        self._draw_recording()

    def _on_audio(self, indata, frames, time_info, status) -> None:
        block = indata[:, 0].copy()
        self.rec.append(block)
        self.level = float(np.sqrt(np.mean(block * block))) if block.size else 0.0
        self.engine.cmds.put(("audio", block))

    def _close_stream(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                log.exception("closing the microphone failed")
            self.stream = None

    def _cancel_auto_stop(self) -> None:
        if self.auto_stop is not None:
            self.root.after_cancel(self.auto_stop)
            self.auto_stop = None

    def _auto_stop(self) -> None:
        self.auto_stop = None
        if self.state == "recording":
            log.info("recording reached the 10 minute limit")
            self.stop_recording()

    def stop_recording(self) -> None:
        self.state = "finishing"
        self.hotkeys.esc(False)
        self._cancel_auto_stop()
        self.overlay.show(TXT_WRITING)
        self.root.after(200, self._finish_recording)   # keep listening briefly: the last word is often still in the air

    def _finish_recording(self) -> None:
        self._close_stream()
        full = np.concatenate(self.rec) if self.rec else np.zeros(0, dtype=np.float32)
        self.rec = []
        duration = full.size / RATE
        self.engine.cmds.put(("stop", full, np.zeros(TAIL_SILENCE, dtype=np.float32), duration))
        log.info("recording stopped after %.1f s", duration)

    def cancel(self) -> None:
        self._abort_recording()
        self.engine.cmds.put(("cancel",))
        self.overlay.hide()
        log.info("recording cancelled")

    def _abort_recording(self) -> None:
        self._close_stream()
        self.hotkeys.esc(False)
        self._cancel_auto_stop()
        self.rec = []
        self.state = "idle"

    # -- delivery --

    def _on_result(self, raw: str, duration: float, source: str) -> None:
        self.state = "idle"
        if source == "failed":
            self.overlay.message(TXT_NO_ANSWER, 4)
            return
        text = mark_questions(self.corrections.apply(raw.strip()))
        if not text:
            log.info("nothing recognised (%.1f s)", duration)
            self.overlay.message(TXT_NOTHING, 2)
            return
        append_history(text, raw, duration, source)
        method, ok = self.deliverer.deliver(text)
        log.info("delivered %d characters via %s (%s, %.1f s)", len(text), method, source, duration)
        if ok:
            self.overlay.hide()
        else:
            self.overlay.message(TXT_CLIPBOARD, 5)

    # -- shutdown --

    def quit(self) -> None:
        log.info("quit requested")
        if self.state != "idle":
            self._abort_recording()
        self.engine.cmds.put(("quit",))
        self.engine.join(5)
        self.hotkeys.stop()
        self.root.destroy()


def run_app() -> int:
    import tkinter as tk
    from overlay import make_dpi_aware
    make_dpi_aware()
    if not all((MODELS_DIR / name).exists() for name in MODEL_FILES) or not any(
            (MODELS_DIR / name).exists() for name in WASM_FILES):
        log.error("model files are missing in %s", MODELS_DIR)
        return 1
    root = tk.Tk()
    app = App(root)
    app.start()
    log.info("dictation app started")
    root.mainloop()
    log.info("dictation app stopped")
    return 0


def quit_running() -> int:
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, QUIT_EVENT)
    if not handle:
        print("dictation is not running")
        return 0
    kernel32.SetEvent(handle)
    kernel32.CloseHandle(handle)
    print("quit sent")
    return 0


def decode_audio_file(path: str) -> np.ndarray:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg is not on PATH")
    result = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"],
                            capture_output=True, creationflags=CREATE_NO_WINDOW)
    if result.returncode != 0:
        raise SystemExit("ffmpeg could not read the file")
    return np.frombuffer(result.stdout, dtype="<f4").copy()


def transcribe_file(path: str, stream: bool) -> int:
    samples = decode_audio_file(path)
    corrections = Corrections(CORRECTIONS_PATH)
    ui: queue.Queue = queue.Queue()
    engine = Engine(ui)
    engine.start()
    started = time.monotonic()
    try:
        if stream:
            engine.cmds.put(("start",))
            step = BLOCK
            for i in range(0, samples.size, step):
                engine.cmds.put(("audio", samples[i:i + step]))
            engine.cmds.put(("stop", samples, np.zeros(TAIL_SILENCE, dtype=np.float32), samples.size / RATE))
        else:
            engine.cmds.put(("file", samples))
        while True:
            item = ui.get(timeout=900)
            if item[0] != "partial":
                break
    except queue.Empty:
        print("the engine did not answer", file=sys.stderr)
        return 1
    finally:
        engine.cmds.put(("quit",))
        engine.join(5)
    if item[0] != "result" or item[3] == "failed":
        print("the engine failed", file=sys.stderr)
        return 1
    text = mark_questions(corrections.apply(item[1].strip()))
    print(f"[{item[3]}] {samples.size / RATE:.2f} s audio, {time.monotonic() - started:.2f} s total", file=sys.stderr)
    print(text)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline Persian dictation (F9 to start and stop).")
    parser.add_argument("--quit", action="store_true", help="stop a running instance")
    parser.add_argument("--file", metavar="AUDIO", help="print the corrected transcript of an audio file")
    parser.add_argument("--stream", action="store_true", help="with --file: use the streaming session path")
    args = parser.parse_args(argv)

    setup_logging()
    ensure_corrections()
    if args.quit:
        return quit_running()
    if args.file:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        return transcribe_file(args.file, args.stream)

    mutex = kernel32.CreateMutexW(None, False, SINGLE_MUTEX)
    if not mutex or ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return 0                    # already running: leave quietly
    return run_app()


if __name__ == "__main__":
    sys.exit(main())

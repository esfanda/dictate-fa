"""Installs dictate-fa for the current Windows user. Run it through install.bat.

Downloads the speech model and engine (about 38 MB), checks their SHA-256, makes a
private Python environment, and starts the app. Everything it writes is in
%LOCALAPPDATA%\\dictate-fa, plus one optional shortcut in the Startup folder.

  python install.py                 install, ask about starting with Windows, start
  python install.py --no-start      install only
  python install.py --uninstall     stop the app and remove everything it installed
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_DIR = Path(os.environ["LOCALAPPDATA"]) / "dictate-fa"
MODELS = APP_DIR / "models"
VENV = APP_DIR / "venv"
STARTUP = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/dictate-fa.lnk"

HF = "https://huggingface.co"
SHENAVA = f"{HF}/Reza2kn/Shenava-Rizeh-v1.6/resolve/ba40e475ebb59484ef5ffbfdd7cb030848525e34"
ENGINE = f"{HF}/spaces/lombalo/persian-lombalo-live/resolve/106da301b088fb1d9c8f21f610ab4109a2f471cc"
FILES = {   # pinned versions: the model and the engine build must match each other
    "shenava16.tzf": (f"{SHENAVA}/shenava-rizeh-v1.6.tzf",
                      "df181fd7664592c013d0b8346f41331be16c50ddc7ddea8c38bbc3abe9965fc1"),
    "silero_vad.onnx": (f"{SHENAVA}/silero_vad.onnx",
                        "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"),
    "tinyasr-relaxed.wasm": (f"{ENGINE}/tinyasr-relaxed.wasm",
                             "aa77e7546850d72b02d0b51b1595347cbac09bd838b143000e8d9d9910ecf18b"),
    "tinyasr.wasm": (f"{ENGINE}/tinyasr.wasm",
                     "5cb3bdbcdb5bda57c7cce99320875cfc8c263ba59690bb2f5dc3d30327153b9c"),
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download(models: Path = MODELS) -> None:
    models.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FILES.items():
        target = models / name
        if target.exists() and sha256(target) == digest:
            print(f"  {name}: already here")
            continue
        print(f"  {name}: downloading")
        part = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)
        if sha256(part) != digest:
            part.unlink()
            raise SystemExit(f"{name} did not download correctly. Run install.bat again.")
        part.replace(target)


def environment() -> None:
    python = VENV / "Scripts" / "python.exe"
    if not python.exists():
        venv.create(VENV, with_pip=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                    "-r", str(HERE / "requirements.txt")], check=True)


def startup_shortcut() -> None:
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DF_LINK);"
              "$s.TargetPath=$env:DF_EXE;$s.Arguments='\"'+$env:DF_APP+'\"';$s.WorkingDirectory=$env:DF_DIR;$s.Save()")
    env = dict(os.environ, DF_LINK=str(STARTUP), DF_EXE=str(VENV / "Scripts" / "pythonw.exe"),
               DF_APP=str(HERE / "dictation.py"), DF_DIR=str(HERE))
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, env=env)


def stop_app() -> None:
    python = VENV / "Scripts" / "python.exe"
    if python.exists():
        subprocess.run([str(python), str(HERE / "dictation.py"), "--quit"], capture_output=True)
        time.sleep(3)


def uninstall() -> int:
    stop_app()
    STARTUP.unlink(missing_ok=True)
    shutil.rmtree(APP_DIR, ignore_errors=True)
    if APP_DIR.exists():
        print(f"Some files are still in use. Delete this folder by hand: {APP_DIR}")
        return 1
    print("dictate-fa was removed. You can delete this folder too.")
    return 0


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("dictate-fa only runs on Windows.")
    if "--uninstall" in sys.argv:
        return uninstall()
    if not shutil.which("node"):
        raise SystemExit("Node.js is missing. Install it with:  winget install OpenJS.NodeJS.LTS\n"
                         "then open install.bat again.")
    print("1/3 Speech model and engine")
    download()
    print("2/3 Python packages")
    stop_app()
    environment()
    print("3/3 Ready")
    if "--no-start" in sys.argv:
        return 0
    if input("Start dictate-fa with Windows? [y/N] ").strip().lower() in ("y", "yes"):
        startup_shortcut()
    subprocess.Popen([str(VENV / "Scripts" / "pythonw.exe"), str(HERE / "dictation.py")], cwd=str(HERE))
    print("Running. Click in any text box, press F9, speak in Persian, press F9 again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

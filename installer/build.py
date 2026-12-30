"""Builds dist/dictate-fa-setup.exe, the one file a user runs.

  python installer/build.py

Everything happens in this repository; the downloads and intermediate folders are in build/ (ignored by git):
  1. build/venv          PyInstaller and the app's requirements, in a private virtual environment.
  2. build/node          node.exe of NODE_VERSION (win-x64) from nodejs.org, checked against SHASUMS256.txt.
  3. build/models        the four model and engine files, through install.download (the same pinned
                         URLs and SHA-256 that install.py uses).
  4. build/pyi-dist      the PyInstaller freeze of dictation.py (installer/dictate-fa.spec), no UPX.
  5. build/stage         that folder plus node.exe, engine.mjs, corrections.json, fonts, models and licenses.
  6. dist/               dictate-fa-setup.exe, made by Inno Setup 6 (installer/dictate-fa.iss).
                         Inno Setup is installed with winget when it is missing.
At the end it prints the size and the SHA-256 of the setup file.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

INSTALLER = Path(__file__).resolve().parent
ROOT = INSTALLER.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
NODE_VERSION = "v26.15.1"          # current Node.js LTS; checked against nodejs.org's SHASUMS256.txt
PYINSTALLER = "pyinstaller==6.22.3"
INNO_WINGET_ID = "JRSoftware.InnoSetup"
SETUP_NAME = "dictate-fa-setup.exe"

sys.path.insert(0, str(ROOT))      # install.py holds the model URLs and their SHA-256 hashes


def say(message: str) -> None:
    print(message, flush=True)


def run(cmd: list) -> None:
    say("  $ " + " ".join(str(part) for part in cmd))
    subprocess.run([str(part) for part in cmd], check=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode("utf-8")


def fetch(url: str, target: Path) -> None:
    part = target.with_name(target.name + ".part")
    with urllib.request.urlopen(url, timeout=300) as response, open(part, "wb") as out:
        shutil.copyfileobj(response, out)
    part.replace(target)


def make_venv() -> Path:
    python = BUILD / "venv" / "Scripts" / "python.exe"
    if not python.exists():
        run([sys.executable, "-m", "venv", BUILD / "venv"])
    run([python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
         "-r", ROOT / "requirements.txt", PYINSTALLER])
    return python


def node_files() -> tuple[Path, Path]:
    name = f"node-{NODE_VERSION}-win-x64.zip"
    url = f"https://nodejs.org/dist/{NODE_VERSION}"
    digest = None
    for line in fetch_text(f"{url}/SHASUMS256.txt").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == name:
            digest = parts[0]
    if digest is None:
        raise SystemExit(f"{name} is not listed in SHASUMS256.txt")
    downloads = BUILD / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / name
    if not (archive.exists() and sha256(archive) == digest):
        say(f"  downloading {name}")
        fetch(f"{url}/{name}", archive)
    if sha256(archive) != digest:
        archive.unlink()
        raise SystemExit(f"{name} does not match SHASUMS256.txt; the download was removed")
    folder = BUILD / "node"
    folder.mkdir(parents=True, exist_ok=True)
    prefix = f"node-{NODE_VERSION}-win-x64/"
    wanted = ((prefix + "node.exe", folder / "node.exe"), (prefix + "LICENSE", folder / "NODE-LICENSE.txt"))
    with zipfile.ZipFile(archive) as zf:
        for member, target in wanted:
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    reported = subprocess.run([str(folder / "node.exe"), "--version"], capture_output=True, text=True, check=True)
    if reported.stdout.strip() != NODE_VERSION:
        raise SystemExit(f"node.exe reports {reported.stdout.strip()}, expected {NODE_VERSION}")
    return folder / "node.exe", folder / "NODE-LICENSE.txt"


def model_files() -> Path:
    import install
    target = BUILD / "models"
    install.download(target)
    return target


def freeze(python: Path) -> Path:
    run([python, "-m", "PyInstaller", "--noconfirm",
         "--distpath", BUILD / "pyi-dist", "--workpath", BUILD / "pyi-work",
         INSTALLER / "dictate-fa.spec"])
    frozen = BUILD / "pyi-dist" / "dictate-fa"
    if not (frozen / "dictate-fa.exe").exists() or not (frozen / "dictate-fa-cli.exe").exists():
        raise SystemExit("PyInstaller did not produce both programs")
    return frozen


def stage(frozen: Path, node: Path, node_license: Path, models: Path) -> Path:
    out = BUILD / "stage" / "dictate-fa"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(frozen, out)
    shutil.copy2(node, out / "node.exe")
    shutil.copy2(node_license, out / "NODE-LICENSE.txt")
    shutil.copy2(ROOT / "engine.mjs", out / "engine.mjs")
    shutil.copy2(ROOT / "corrections.json", out / "corrections.json")
    shutil.copytree(ROOT / "fonts", out / "fonts")
    shutil.copytree(models, out / "models")
    shutil.copy2(ROOT / "LICENSE", out / "LICENSE")
    shutil.copy2(ROOT / "THIRD-PARTY.txt", out / "THIRD-PARTY.txt")
    return out


def find_iscc() -> Path:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    say("  Inno Setup 6 is missing; installing it with winget (per user, no administrator prompt)")
    run(["winget", "install", "--id", INNO_WINGET_ID, "-e", "--scope", "user",
         "--accept-package-agreements", "--accept-source-agreements"])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise SystemExit("Inno Setup 6 was not found after winget finished")


def compile_setup(iscc: Path, staged: Path, version: str) -> Path:
    run([iscc, "/Qp", f"/DAppVersion={version}", f"/DStageDir={staged}", INSTALLER / "dictate-fa.iss"])
    setup = DIST / SETUP_NAME
    if not setup.exists():
        raise SystemExit("Inno Setup did not produce the setup file")
    return setup


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("The installer is built on Windows only.")
    version = (INSTALLER / "VERSION").read_text(encoding="utf-8").strip()
    say(f"dictate-fa {version}")
    say("1/6 build environment")
    python = make_venv()
    say(f"2/6 Node.js {NODE_VERSION}")
    node, node_license = node_files()
    say("3/6 speech model and engine")
    models = model_files()
    say("4/6 freeze the Python app (PyInstaller)")
    frozen = freeze(python)
    say("5/6 stage the files")
    staged = stage(frozen, node, node_license, models)
    say(f"  staged in {staged}")
    say("6/6 build the setup file (Inno Setup)")
    setup = compile_setup(find_iscc(), staged, version)
    size = setup.stat().st_size
    say(f"file: {setup}")
    say(f"size: {size} bytes ({size / 1048576:.1f} MiB)")
    say(f"sha256: {sha256(setup)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

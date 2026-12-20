"""Updating the mod from its GitHub releases, out loud.

At start the installed mod asks GitHub for the newest published release. If it
is newer than this one, a plain Windows Yes/No box asks whether to update --
a standard dialog, which every screen reader reads without help. On Yes:

    1. the mod downloads the setup, saying how far it has got at a quarter,
       a half and three quarters;
    2. it copies itself to the temporary folder and starts that copy as the
       helper, then quits -- the installer cannot replace a program that is
       running, and the copy is not in the folder being replaced;
    3. the helper runs the setup silently. The setup writes how far it has got
       to a small file (see CurInstallProgressChanged in the .iss), and the
       helper says the same quarters, then "Setting up Fallout 2" while the
       setup puts the scripts into the game;
    4. the helper says whether it worked and starts the mod again, as it was
       started, so a game launch carries on into the game.

**Milestones, not beeps, and never silence.** Between pressing Yes and the
game starting there are three programs taking turns, and a player who hears
nothing cannot tell working from hung. Every step says so when it starts, and
anything longer than a moment says its quarters.

No means "not this version": the box comes back when the next one is out, not
on every start. [updates] check = no in access.ini turns the question off.

Only the installed program updates. Run from the repo there is nothing to
replace, and a developer does not want to be asked.
"""

from __future__ import annotations

import configparser
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

from . import paths
from .i18n import tr
from .version import VERSION

REPO = "DoctorBoomstick/Access-Never-Changes"
LATEST_URL = "https://api.github.com/repos/{}/releases/latest".format(REPO)
ASSET = re.compile(r"^AccessNeverChanges-(\d+(?:\.\d+)*)-setup\.exe$", re.I)

# The quarters said aloud, while downloading and while installing.
MILESTONES = (25, 50, 75)

# Short: this runs before the game starts, and a player offline should not
# notice it happened.
CHECK_TIMEOUT = 5.0
# Per read, not for the whole download.
DOWNLOAD_TIMEOUT = 30.0

STATE_NAME = "updates.ini"
STAGE_NAME = "AccessNeverChanges-update"
HELPER_COMMAND = "update-helper"
# Leftovers from an update older than this are cleared at start. Not sooner:
# the helper is still running for a moment after it starts the mod again.
STALE_SECONDS = 3600


def say(speaker, text: str) -> None:
    print("[update] {}".format(text), flush=True)
    if speaker is not None:
        try:
            speaker.speak(text)
        except Exception as exc:
            print("[update] could not speak: {}".format(exc), flush=True)


# -- versions and releases ----------------------------------------------------


def parse_version(text: str) -> Optional[Tuple[int, ...]]:
    """"v1.0.4" or "1.0.4" as (1, 0, 4); None for anything else."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip(), re.I)
    if not match:
        return None
    parts = tuple(int(p) for p in match.group(1).split("."))
    # 1.0 and 1.0.0 are the same release.
    while len(parts) > 1 and parts[-1] == 0:
        parts = parts[:-1]
    return parts


def newer(remote: str, local: str = VERSION) -> bool:
    r, l = parse_version(remote), parse_version(local)
    return r is not None and l is not None and r > l


class Release(NamedTuple):
    version: str
    url: str
    size: int
    sha256: str = ""


def release_from(data: dict) -> Optional[Release]:
    """The setup in a GitHub release, from the API's answer; None if it has none.

    Drafts and prereleases never get here -- /releases/latest leaves them out --
    but the check is kept anyway, so a draft cannot reach a player.
    """
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    for asset in data.get("assets") or []:
        match = ASSET.match(asset.get("name") or "")
        if not match or not asset.get("browser_download_url"):
            continue
        version = (data.get("tag_name") or "").lstrip("vV")
        if parse_version(version) is None:
            version = match.group(1)
        digest = asset.get("digest") or ""
        return Release(version=version, url=asset["browser_download_url"],
                       size=int(asset.get("size") or 0),
                       sha256=digest[7:].lower() if digest.startswith("sha256:") else "")
    return None


def _request(url: str, accept: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={
        "Accept": accept,
        "User-Agent": "AccessNeverChanges/{}".format(VERSION),
    })


def fetch_latest(opener=urllib.request.urlopen,
                 timeout: float = CHECK_TIMEOUT) -> Optional[Release]:
    """The newest published release, or None if GitHub could not be asked."""
    try:
        with opener(_request(LATEST_URL, "application/vnd.github+json"),
                    timeout=timeout) as reply:
            return release_from(json.loads(reply.read().decode("utf-8")))
    except Exception as exc:
        print("[update] could not check for updates: {}".format(exc), flush=True)
        return None


# -- "not this version" -------------------------------------------------------


def state_path() -> str:
    return os.path.join(paths.app_dir(), STATE_NAME)


def skipped(path: Optional[str] = None) -> str:
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(path or state_path(), encoding="utf-8")
    except (OSError, configparser.Error):
        return ""
    return cfg.get("updates", "skipped", fallback="").strip()


def skip(version: str, path: Optional[str] = None) -> None:
    try:
        with open(path or state_path(), "w", encoding="utf-8") as fh:
            fh.write("; Written by the mod: the update you said no to. "
                     "Delete this file to be asked again.\n"
                     "[updates]\nskipped = {}\n".format(version))
    except OSError as exc:
        print("[update] could not note the skipped version: {}".format(exc),
              flush=True)


# -- spoken progress ----------------------------------------------------------


class Milestones:
    """Which quarter, if any, a new percentage has just reached.

    Only the highest one crossed is returned: a download that jumps from 10 to
    80 percent says "75", not three sentences in a row.
    """

    def __init__(self, marks: Sequence[int] = MILESTONES) -> None:
        self.marks = tuple(sorted(marks))
        self.said = 0

    def reached(self, percent: float) -> Optional[int]:
        due = [m for m in self.marks if self.said < m <= percent]
        if not due:
            return None
        self.said = due[-1]
        return due[-1]


def percent_of(done: int, total: int) -> float:
    return 100.0 * done / total if total > 0 else 0.0


def download(release: Release, dest: str, speaker=None,
             opener=urllib.request.urlopen, chunk: int = 1 << 16) -> bool:
    """Fetch the setup to `dest`, saying the quarters. True if it arrived whole."""
    marks = Milestones()
    digest = hashlib.sha256()
    done = 0
    try:
        with opener(_request(release.url, "application/octet-stream"),
                    timeout=DOWNLOAD_TIMEOUT) as reply, open(dest, "wb") as out:
            total = release.size or int(reply.headers.get("Content-Length") or 0)
            while True:
                block = reply.read(chunk)
                if not block:
                    break
                out.write(block)
                digest.update(block)
                done += len(block)
                mark = marks.reached(percent_of(done, total))
                if mark is not None:
                    say(speaker, tr("update.downloading_percent",
                                    "Downloading, {percent} percent.", percent=mark))
    except Exception as exc:
        print("[update] download failed after {} bytes: {}".format(done, exc),
              flush=True)
        return False
    if release.size and done != release.size:
        print("[update] got {} bytes of {}".format(done, release.size), flush=True)
        return False
    if release.sha256 and digest.hexdigest() != release.sha256:
        print("[update] the download does not match GitHub's checksum", flush=True)
        return False
    return True


# -- asking -------------------------------------------------------------------

MB_YESNO = 0x4
MB_ICONQUESTION = 0x20
MB_SETFOREGROUND = 0x10000
MB_TOPMOST = 0x40000
IDYES = 6


def ask(release: Release) -> bool:
    """A Windows Yes/No box: read by every screen reader, with nothing to learn."""
    # Three lines rather than one with breaks in it: each is a line of the
    # language file, which has no way to write a line break.
    text = "\n\n".join((
        tr("update.question", "Access Never Changes {new} is out. You have {old}.",
           new=release.version, old=VERSION),
        tr("update.question_how", "Update now? The mod will download it, install "
           "it and start again, and say how far it has got as it goes. Windows "
           "will ask permission to install."),
        tr("update.question_no", "If you choose No, you will not be asked about "
           "this version again, only about the next one."),
    ))
    try:
        answer = ctypes.windll.user32.MessageBoxW(
            None, text, tr("update.title", "Access Never Changes update"),
            MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND | MB_TOPMOST)
    except Exception as exc:
        print("[update] could not ask: {}".format(exc), flush=True)
        return False
    return answer == IDYES


# -- handing over to the helper -----------------------------------------------


def stage_dir() -> str:
    return os.path.join(tempfile.gettempdir(), STAGE_NAME)


def clear_stale(folder: Optional[str] = None, now: Callable[[], float] = time.time,
                age: float = STALE_SECONDS) -> None:
    """Remove a finished update's leftovers: the setup and the helper's copy."""
    folder = folder or stage_dir()
    try:
        if now() - os.path.getmtime(folder) < age:
            return
    except OSError:
        return
    shutil.rmtree(folder, ignore_errors=True)


def stage_helper(app: str, folder: str) -> str:
    """Copy the installed program into `folder`; returns the copy's exe.

    The whole program, because the helper is the program: the same speech, the
    same words in the same language. Logs and settings stay behind.
    """
    exe = os.path.basename(sys.executable)
    os.makedirs(folder, exist_ok=True)
    shutil.copy2(os.path.join(app, exe), os.path.join(folder, exe))
    for name in os.listdir(app):
        src = os.path.join(app, name)
        if name.lower().endswith(".dll"):
            shutil.copy2(src, os.path.join(folder, name))
        elif name in ("_internal", paths.LANG_DIR_NAME) and os.path.isdir(src):
            shutil.copytree(src, os.path.join(folder, name), dirs_exist_ok=True)
    return os.path.join(folder, exe)


def helper_args(setup: str, app: str, progress: str, version: str, speech: str,
                language: str, pid: int, relaunch: Sequence[str]) -> List[str]:
    return [HELPER_COMMAND, "--setup", setup, "--app", app,
            "--progress", progress, "--version", version, "--speech", speech,
            "--language", language, "--wait-pid", str(pid), "--"] + list(relaunch)


def offer(settings, speaker, relaunch: Sequence[str], language: str,
          speech: str = "auto") -> bool:
    """Check, ask, download and hand over. True means: quit now, the helper has it.

    Every failure answers False and the mod starts as it would have, having
    said what happened -- an update that cannot happen must never be the reason
    a player cannot play.
    """
    if not paths.frozen() or not settings.check_updates:
        return False
    clear_stale()
    if game_running():
        # Its scripts would be replaced under it. Next start will ask.
        print("[update] the game is running; not checking", flush=True)
        return False
    release = fetch_latest()
    if release is None:
        return False
    print("[update] newest is {}, this is {}".format(release.version, VERSION),
          flush=True)
    if not newer(release.version) or release.version == skipped():
        return False
    if not ask(release):
        skip(release.version)
        return False

    folder = stage_dir()
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    setup = os.path.join(folder, "setup.exe")
    say(speaker, tr("update.downloading",
                    "Downloading Access Never Changes {version}, {size} megabytes.",
                    version=release.version,
                    size=max(1, round(release.size / (1024 * 1024)))))
    if not download(release, setup, speaker):
        say(speaker, tr("update.download_failed",
                        "The update could not be downloaded. Starting the "
                        "version you have."))
        return False
    try:
        exe = stage_helper(paths.app_dir(), os.path.join(folder, "helper"))
        subprocess.Popen(
            [exe] + helper_args(setup, paths.app_dir(),
                                os.path.join(folder, "progress.txt"),
                                release.version, speech, language,
                                os.getpid(), relaunch),
            cwd=folder, close_fds=True)
    except Exception as exc:
        print("[update] could not start the helper: {}".format(exc), flush=True)
        say(speaker, tr("update.no_helper",
                        "The update could not be started. Starting the version "
                        "you have."))
        return False
    say(speaker, tr("update.downloaded",
                    "Download complete. Windows will now ask permission to install."))
    return True


def game_running() -> bool:
    try:
        from .memory.process import FALLOUT_EXE_NAMES, find_pids

        return bool(find_pids(FALLOUT_EXE_NAMES))
    except Exception:
        return False


# -- the helper ---------------------------------------------------------------

SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x102
SEE_MASK_NOCLOSEPROCESS = 0x40
SEE_MASK_NOASYNC = 0x100
SW_HIDE = 0
ERROR_CANCELLED = 1223

# Inno Setup's exit codes for a player who said no: at the UAC prompt, or
# cancelling before or during the install.
CANCELLED_CODES = (2, 5)


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
        ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def setup_parameters(app: str, progress: str, log: str) -> str:
    """Inno Setup's switches: no windows, no questions, our progress file.

    /DIR names the folder already installed in, rather than trusting the
    wizard's game page to work it out with no one to look at it.
    """
    return ('/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="{}" '
            '/PROGRESSFILE="{}" /LOG="{}"'.format(app, progress, log))


def read_progress(path: str) -> str:
    """What the setup last wrote: a percentage, "game" or "attention"; "" if nothing."""
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            return fh.read().strip().lower()
    except OSError:
        return ""


class InstallWatch:
    """Turns what the setup writes into things to say, each said once."""

    def __init__(self) -> None:
        self.marks = Milestones()
        self.setting_up = False
        self.attention = False

    def see(self, text: str) -> Optional[str]:
        if text.isdigit():
            mark = self.marks.reached(int(text))
            if mark is not None:
                return tr("update.installing_percent",
                          "Installing, {percent} percent.", percent=mark)
            return None
        if text == "attention":
            self.attention = True
            return None
        if text == "game" and not self.setting_up:
            self.setting_up = True
            return tr("update.setting_up", "Setting up Fallout 2.")
        return None


def wait_for_pid(pid: int, timeout: float = 30.0) -> None:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return  # already gone
    try:
        kernel32.WaitForSingleObject(handle, int(timeout * 1000))
    finally:
        kernel32.CloseHandle(handle)


def run_setup(setup: str, params: str, on_tick: Callable[[], None]) -> int:
    """Run the setup (it asks Windows for admin itself) and wait; its exit code.

    ShellExecuteEx rather than subprocess: a program that needs admin cannot be
    started with CreateProcess at all, and this way Windows asks for it.
    """
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb = "open"
    info.lpFile = setup
    info.lpParameters = params
    info.lpDirectory = os.path.dirname(setup)
    info.nShow = SW_HIDE
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.windll.kernel32
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        print("[update] the setup did not start: error {}".format(error), flush=True)
        return CANCELLED_CODES[0] if error == ERROR_CANCELLED else -1
    try:
        while kernel32.WaitForSingleObject(info.hProcess, 250) == WAIT_TIMEOUT:
            on_tick()
        on_tick()
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)


def outcome(code: int, attention: bool, version: str) -> str:
    if code == 0 and attention:
        return tr("update.done_attention",
                  "Update installed, version {version}, but Fallout 2 needs "
                  "attention. install.log in the mod's folder says what.",
                  version=version)
    if code == 0:
        return tr("update.done", "Update installed. This is Access Never "
                  "Changes {version}.", version=version)
    if code in CANCELLED_CODES:
        return tr("update.cancelled",
                  "Update cancelled. Starting the version you have.")
    return tr("update.failed",
              "The update did not install. Starting the version you have.")


def run_helper(argv: Sequence[str], speaker_for=None) -> int:
    """`update-helper ...`: install, say how it went, start the mod again."""
    import argparse

    from . import i18n

    ap = argparse.ArgumentParser(prog=HELPER_COMMAND)
    for name in ("--setup", "--app", "--progress", "--version", "--speech",
                 "--language"):
        ap.add_argument(name, required=True)
    ap.add_argument("--wait-pid", type=int, default=0)
    ap.add_argument("relaunch", nargs="*")
    args = ap.parse_args(list(argv))

    i18n.init(args.language)
    if speaker_for is None:
        from .speech.backends import get_speaker as speaker_for
    speaker = speaker_for(prefer=None if args.speech == "auto" else args.speech)
    if args.wait_pid:
        wait_for_pid(args.wait_pid)

    say(speaker, tr("update.installing", "Installing the update."))
    try:
        os.remove(args.progress)
    except OSError:
        pass
    watch = InstallWatch()

    def tick() -> None:
        line = watch.see(read_progress(args.progress))
        if line:
            say(speaker, line)

    log = os.path.join(os.path.dirname(args.setup), "setup.log")
    code = run_setup(args.setup, setup_parameters(args.app, args.progress, log), tick)
    print("[update] the setup ended with {}".format(code), flush=True)
    say(speaker, outcome(code, watch.attention, args.version))

    exe = os.path.join(args.app, os.path.basename(sys.executable))
    try:
        subprocess.Popen([exe] + list(args.relaunch) + ["--no-update-check"],
                         cwd=args.app, close_fds=True)
    except OSError as exc:
        print("[update] could not start the mod again: {}".format(exc), flush=True)
    # The Windows voice speaks from inside this process: let it finish.
    time.sleep(5)
    return 0

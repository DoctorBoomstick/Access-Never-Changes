"""Markers: names the player puts on hexes, typed in and read back.

Shift and M on a map starts one on the look cursor's hex. From then until Enter
or Escape the keyboard is a typewriter: gl_world.ssl takes every key from the
game, so typing an I does not open the inventory, and this reads back each
letter as it is typed.

**The two halves each do the half they can.** The script hears scancodes and
cannot turn them into letters -- that needs the player's keyboard layout, which
only Windows knows. The listener here hears the same keys as characters, in the
layout the player typed them in, accents and all. So the letters are put
together here, and the finished name is written into a file the script reads.
The script places the marker and says so, and that line is what is announced:
nothing is claimed until the script has done it.

**One file per name, written the instant Enter goes down.** sfall reads an ini
file once and keeps it until the next load -- a missing one included -- so a
single inbox file rewritten for every name was read at load and never again,
and every marker was "not saved". The script names a fresh file for each
marker (`mark<number>.ini`, the number in its `markbegin` line), and this
writes it from inside the keyboard hook, before the game has the Enter key: by
the time the script asks for the file, it is there. The script retries under
other spellings of the path if it somehow is not.

**Typing begins on the key, not on the script's answer.** The script's line
saying it has started takes a tick or two to arrive, and a fast typist's first
letter would be lost in that gap. So the listener starts collecting straight
away, and the letters wait, unspoken, until the script confirms. If it never
does -- a menu was open, so the script left the key alone -- the letters are
thrown away after `CONFIRM_SECONDS`, because they went to the game.
"""

from __future__ import annotations

import glob
import os
import re
import threading
import time
from typing import List, Optional

from .. import codepage
from ..i18n import tr

# Beside the scripts' keys, in the folder sfall reads relative to the game.
MARKS_DIR = "Access Never Changes"
SETTINGS_NAME = "marker_settings.ini"
# Where shared markers live, written by the script. Named so the manual can
# point a player at it.
MARKERS_NAME = "markers.ini"
# Left behind by 1.0.3's first build, which used one file for every name.
OLD_INBOX_NAME = "marker_inbox.ini"

MAX_LENGTH = 60
CONFIRM_SECONDS = 1.5

IDLE = "idle"
PENDING = "pending"   # the key was pressed; the script has not answered yet
TYPING = "typing"

ENTER_VK = 13
ESCAPE_VK = 27
BACKSPACE_VK = 8

_BEGIN = re.compile(r"WORLD:markbegin (-?\d+)\|([^|]*)\|(\d+)\|")
_PLACED = re.compile(r"WORLD:markplaced (\d+)\|([^|]*)\|")
_ENDED = re.compile(r"WORLD:mark(?:removed|lost) (\d+)\|")


def name_file(game_dir: str, token: int) -> str:
    return os.path.join(game_dir, MARKS_DIR, "mark{}.ini".format(token))


def settings_path(game_dir: str) -> str:
    return os.path.join(game_dir, MARKS_DIR, SETTINGS_NAME)


def clean(text: str) -> str:
    """A name the script can carry. A bar would end its log line early."""
    text = "".join(c for c in text if c.isprintable() and c != "|")
    return " ".join(text.split())


def _said_char(c: str) -> str:
    if c == " ":
        return tr("markers.space", "space")
    return c


def _write(path: str, lines: List[str]) -> bool:
    """Write an ini file whole, in the game's codepage, and swap it in."""
    data = ("\r\n".join(lines) + "\r\n").encode(codepage.game(), errors="replace")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        print("[markers] could not write {}: {}".format(path, exc), flush=True)
        return False


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


class MarkerTyping:
    """The name being typed, shared between the listener and the main loop.

    `start` and `feed` run on the listener's thread; `handle` and `drain` on
    the main loop. Everything they share is behind one lock.
    """

    def __init__(self, shared: bool = True) -> None:
        self.shared = shared
        self._lock = threading.Lock()
        self.state = IDLE
        self.text = ""
        self.existing = ""
        # The number the script gave this marker's file.
        self.token: Optional[int] = None
        # Where the game is, from the main loop: the listener writes the name
        # file and has no other way to know.
        self.game_dir: Optional[str] = None
        self._started = 0.0
        self._said: List[str] = []
        # What the marker being finished was called before, for the wording
        # of the answer: an empty name removes one, or places nothing.
        self._was = ""
        self._settings_written = False

    # -- the listener's thread ------------------------------------------------

    def active(self) -> bool:
        with self._lock:
            return self._live()

    def _live(self) -> bool:
        if self.state == PENDING and time.time() - self._started > CONFIRM_SECONDS:
            self.state = IDLE
            self.text = ""
        return self.state != IDLE

    def start(self) -> None:
        """The marker key was pressed on a map."""
        with self._lock:
            self.state = PENDING
            self.text = ""
            self.existing = ""
            self.token = None
            self._started = time.time()

    def feed(self, vk: Optional[int], char: Optional[str], ctrl: bool = False) -> bool:
        """One key while a name is open. True if it was the name's."""
        with self._lock:
            if not self._live():
                return False
            typing = self.state == TYPING
            if vk == ENTER_VK:
                if typing:
                    self._finish()
                else:
                    self.state = IDLE
                return True
            if vk == ESCAPE_VK:
                if typing:
                    self._said.append(tr("markers.cancelled", "Cancelled."))
                self.state = IDLE
                self.text = ""
                return True
            if vk == BACKSPACE_VK:
                if self.text:
                    gone = self.text[-1]
                    self.text = self.text[:-1]
                    if typing:
                        self._said.append(_said_char(gone))
                return True
            if ctrl or not char or (char != " " and not clean(char)):
                # Not a letter: an arrow, a function key, a Control chord.
                # Still the name's, so the game does not get it either.
                return True
            if len(self.text) >= MAX_LENGTH:
                if typing:
                    self._said.append(tr("markers.too_long", "That is as long as a name can be."))
                return True
            self.text += char
            if typing:
                self._said.append(_said_char(char))
            return True

    def _finish(self) -> None:
        """Hand the name over now, on whichever thread saw Enter first."""
        name = clean(self.text)
        self._was = self.existing
        self.state = IDLE
        self.text = ""
        if self.game_dir and self.token is not None:
            _write(name_file(self.game_dir, self.token), [
                "; Written by Access Never Changes, for its scripts. Nothing to edit here.",
                "[settings]",
                "shared={}".format(1 if self.shared else 0),
                "[inbox]",
                "ok=1",
                "text={}".format(name),
            ])

    # -- the main loop ----------------------------------------------------------

    def handle(self, line: str) -> List[str]:
        """A WORLD:mark line from the script. Returns what to say."""
        with self._lock:
            m = _BEGIN.match(line)
            if m:
                self.existing = m.group(2).strip()
                self.token = int(m.group(3))
                if self.state == IDLE:
                    # The script started one this side never saw the key for.
                    # It is taking the keys now, so follow it.
                    self._started = time.time()
                    self.text = ""
                self.state = TYPING
                if self.existing:
                    said = tr("markers.rename",
                              "Marker {name}. Type a new name and press Enter, "
                              "or Enter on its own to remove it.",
                              name=self.existing)
                else:
                    said = tr("markers.new", "New marker. Type a name and press Enter.")
                if self.text:
                    said = "{} {}".format(said, self.text)
                return [said]
            if line.startswith("WORLD:markcancel"):
                # Escape, as the script saw it. Normally this side saw it first.
                if self.state != IDLE:
                    self.state = IDLE
                    self.text = ""
                    return [tr("markers.cancelled", "Cancelled.")]
                return []
            if line.startswith("WORLD:markenter"):
                # Normally this side saw Enter first and has already written
                # the name. If not, write it now: the script is still trying.
                if self.state == TYPING:
                    self._finish()
                return []
            m = _PLACED.match(line)
            if m:
                self._tidy(int(m.group(1)))
                name = m.group(2).strip()
                if self._was:
                    return [tr("markers.renamed", "Marker renamed {name}.", name=name)]
                return [tr("markers.placed", "Marker placed: {name}.", name=name)]
            m = _ENDED.match(line)
            if m:
                self._tidy(int(m.group(1)))
                if line.startswith("WORLD:marklost"):
                    return [tr("markers.lost", "The marker was not saved.")]
                if self._was:
                    return [tr("markers.removed", "Marker {name} removed.", name=self._was)]
                return [tr("markers.nothing", "No name, so no marker.")]
        return []

    def _tidy(self, token: int) -> None:
        """The script is done with a name's file."""
        if self.game_dir:
            _remove(name_file(self.game_dir, token))

    def drain(self, game_dir: Optional[str]) -> List[str]:
        """What to say now. Also where the game is, for the listener."""
        with self._lock:
            said, self._said = self._said, []
            if game_dir:
                self.game_dir = game_dir
        if game_dir and not self._settings_written:
            self._settings_written = True
            self._start_clean(game_dir)
        return said

    def _start_clean(self, game_dir: str) -> None:
        """Write the setting the script reads at load, and sweep up old files.

        Name files are only left behind if the game closed mid-marker. Any
        still there now belong to a session that has ended.
        """
        _write(settings_path(game_dir), [
            "; Written by Access Never Changes from access.ini. Edit that, not this.",
            "[settings]",
            "shared={}".format(1 if self.shared else 0),
        ])
        folder = os.path.join(game_dir, MARKS_DIR)
        for path in glob.glob(os.path.join(folder, "mark[0-9]*.ini")):
            _remove(path)
        _remove(os.path.join(folder, OLD_INBOX_NAME))

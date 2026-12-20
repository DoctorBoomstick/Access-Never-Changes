"""Set off across the world map, and only say so once the engine agrees.

Two ways to start travelling, because the engine has two and they are good at
different things.

**The list of places.** The world map's right-hand panel holds seven buttons
with consecutive event codes from 350, backed by an array of area indices the
engine builds when the map opens. Pressing one sets the destination to that
area's world position -- the engine's own code at 0x004C034E looks the row up,
checks the area is known, and calls the same "go here" routine a click on the
map calls. Those codes are Control with F1 to F7, so a row is a keystroke.
This is the better route whenever the target is a place: nothing has to be
scrolled into view or pointed at, and the destination that comes back is the
area's exact coordinates.

**A click on the map.** For everywhere else -- an empty square, somewhere the
player has not been, a place with no row in the list (the Toxic Caves have
none), a spot a quest described rather than named. The conversion
is exact in both directions (see worldmap.to_screen), so this is a matter of
putting the pointer on a computed point, which `pointer.aim_to` already does by
nudging and reading back rather than by trusting a mouse command.

Either way **the destination is read out of the engine afterwards and checked
before anything is spoken.** That is the rule the rest of the mod follows, and
here it is unusually strong: the engine stores the destination as two integers,
so the check is an exact match rather than a tolerance. If the click missed, or
landed on a different square, or the engine declined it, the numbers say so and
the mod says so instead of announcing a journey that is not happening.
"""

from __future__ import annotations

import time
from typing import Optional, Tuple

from ..input.send import (guarded_click, guarded_tap, guarded_tap_with,
                          require_focus)
from ..memory.process import Process
from . import pointer, uiwindow, worldmap
from ..i18n import tr

# The world map window, and the button that identifies it. Size alone will not
# do -- the character sheet, the Pip-Boy and the save screen are all 640x480 --
# so it is named by a control only it has. Code 84 is the town-view button.
PANEL_W = worldmap.WINDOW_W
PANEL_H = worldmap.WINDOW_H
TOWN_VIEW_CODE = 84

# How long the mouse button is held down for a click on this screen. **The
# world map misses short clicks.** The engine reads the button as it is at that
# moment, once a frame (GNW's mouse is polled, not queued like the keyboard),
# and sfall's WorldMapFPSPatch puts WorldMapDelay2 -- 66 ms here -- between this
# screen's frames. The usual 60 ms click fell between two of them: the pointer
# was measured on the right square every time, and the journey never started.
# A quarter of a second spans several frames. The engine acts on the release,
# and only once, so holding longer costs nothing but the wait.
CLICK_HOLD = 0.25

# How long to give the engine to record a destination after a click. It is set
# synchronously inside the input handler, so this only has to outlast one frame;
# a fifth of a second is many frames and still short enough that a failure is
# reported while the player still has the key press in mind.
CONFIRM_SECONDS = 0.25
CONFIRM_POLL = 0.02

# Scrolling the view to bring a square into it. The engine binds the arrow keys
# to this itself, so the mod presses the game's own keys rather than reaching
# for a button -- but how far one press scrolls is not written down anywhere, so
# it is measured: press, read the offset back, and stop when the target is in
# view or the offset stops moving. One press is 20 pixels and the world is
# about 1400 across, so a hundred presses reaches any corner from any other.
MAX_SCROLLS = 100
# How far inside the edge of the view a point must be before it is clicked.
VIEW_MARGIN = 4


def panel(proc: Process) -> Optional[uiwindow.Window]:
    """The world map window, with its buttons."""
    return uiwindow.live_window_with(proc, PANEL_W, PANEL_H,
                                     release=TOWN_VIEW_CODE)


def _destination_is(proc: Process, want: Tuple[int, int],
                    deadline: float) -> bool:
    while time.time() < deadline:
        if worldmap.destination(proc) == want:
            return True
        time.sleep(CONFIRM_POLL)
    return worldmap.destination(proc) == want


def travel_to_area(proc: Process, hwnd: int, area: worldmap.Area,
                   log_path: Optional[str] = None) -> Tuple[bool, str]:
    """Travel to a place by picking its row in the engine's own list.

    Returns (started, what to say). The engine ignores a row whose area is the
    one already being stood on, so that case is caught here and named rather
    than left to look like a press that failed.

    **All by keyboard.** The list's seven rows are the engine's input codes 350
    to 356 and its two arrows 397 and 401 (0x004C033E, 0x004C03D8). In GNW's
    numbering those are Control with F1 to F7, and Control with Up and Down --
    so a row is picked with a keystroke and nothing is aimed at. The first
    version pointed at the buttons instead, and a pointer that settled on the
    wrong row sent the player nowhere ("The game did not take that") with
    nothing to say why.
    """
    win = panel(proc)
    if win is None:
        return False, tr("worldmap.closed", "The world map is not open.")

    rows = worldmap.town_rows(proc)
    if area.index not in rows:
        return False, ""          # not in the list; the caller falls back

    if worldmap.current_area(proc) == area.index:
        return False, tr("travel.already_there", "You are already at {place}.",
                         place=area.name)

    wanted = rows.index(area.index)
    unreachable = tr("travel.list_unreachable",
                     "Could not reach {place} in the list.", place=area.name)

    # Scroll the list until the wanted entry is one of the seven on screen. The
    # list glides a few pixels a frame to each new row, so every press waits
    # for it to stop before the top row is read back.
    for _ in range(len(rows) + worldmap.ROWS_VISIBLE):
        _list_settle(proc)
        top = worldmap.town_scroll_row(proc)
        if top <= wanted < top + worldmap.ROWS_VISIBLE:
            break
        before = proc.read_i32(worldmap.TOWN_SCROLL)
        guarded_tap_with(hwnd, "lctrl", "down" if wanted > top else "up",
                         settle=0.05)
        _list_settle(proc)
        if proc.read_i32(worldmap.TOWN_SCROLL) == before:
            return False, unreachable
    else:
        return False, unreachable

    index = wanted - worldmap.town_scroll_row(proc)
    if not 0 <= index < worldmap.ROWS_VISIBLE:
        return False, unreachable
    guarded_tap_with(hwnd, "lctrl", "f{}".format(index + 1), settle=0.05)

    if _destination_is(proc, (area.x, area.y),
                       time.time() + CONFIRM_SECONDS):
        return True, tr("travel.going", "Travelling to {place}.", place=area.name)
    return False, tr("travel.refused", "The game did not take that. Still here.")


def _list_settle(proc: Process, timeout: float = 1.0) -> None:
    """Wait for the list of places to stop gliding."""
    deadline = time.time() + timeout
    while worldmap.town_list_moving(proc) and time.time() < deadline:
        time.sleep(CONFIRM_POLL)


def travel_to_point(proc: Process, hwnd: int, wx: int, wy: int,
                    log_path: Optional[str] = None) -> Tuple[bool, str]:
    """Travel to a world position by clicking the map."""
    win = panel(proc)
    if win is None:
        return False, tr("worldmap.closed", "The world map is not open.")
    if worldmap.travelling(proc):
        return False, tr("travel.already", "Already travelling.")

    if not _bring_into_view(proc, hwnd, wx, wy):
        return False, tr("travel.no_scroll", "Could not scroll that square into view.")

    where = worldmap.to_screen(proc, wx, wy, win.left, win.top)
    if where is None:
        return False, tr("travel.off_screen", "That square is not on screen.")

    ok, _landed, why = pointer.aim_ui(proc, hwnd, where[0], where[1],
                                      log_path=log_path)
    if not ok:
        return False, why or tr("travel.no_pointer", "Could not put the pointer there.")
    _trace("before", proc, hwnd, win, where, _landed)
    guarded_click(hwnd, "left", hold=CLICK_HOLD)

    deadline = time.time() + CONFIRM_SECONDS
    got = None
    while time.time() < deadline:
        got = worldmap.destination(proc)
        if got is not None and worldmap.travelling(proc):
            break
        time.sleep(CONFIRM_POLL)
    _trace("after", proc, hwnd, win, where, _landed)
    if got is None or not worldmap.travelling(proc):
        return False, tr("travel.refused", "The game did not take that. Still here.")
    # **The engine's record is the answer.** It holds exactly the world point
    # the click landed on, and the journey is under way to it. The first
    # version compared it against a point worked out from the view -- read
    # after the click, by which time the journey had already dragged the view
    # along -- and so told the player "not travelling" while they walked off.
    # All that is checked now is whether it is the square that was asked for.
    landed_square = (got[0] // worldmap.SUBTILE, got[1] // worldmap.SUBTILE)
    if landed_square != (wx // worldmap.SUBTILE, wy // worldmap.SUBTILE):
        return True, tr("travel.off_by_one", "Travelling, one square off the one you picked.")
    return True, ""


def _trace(when: str, proc: Process, hwnd: int, win, want, landed) -> None:
    """One line in f2access.log around a world map click: what the engine and
    Windows each think, so a click the engine ignores can be told apart from
    one Windows sent somewhere else."""
    import ctypes
    from ctypes import wintypes as wt
    user32 = ctypes.windll.user32
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    fg = user32.GetForegroundWindow()
    under = user32.WindowFromPoint(pt)
    print("[wmclick] {} want={} landed={} win={},{} os_cursor={},{} "
          "game_rect={},{},{},{} foreground={} under_cursor={} game={} "
          "engine_mouse={} walking={} dest={} player={} scroll={} dpi={}".format(
              when, want, landed, win.left, win.top, pt.x, pt.y,
              rect.left, rect.top, rect.right, rect.bottom,
              fg == hwnd, under, hwnd, pointer.MenuMouse(proc).read(),
              worldmap.travelling(proc), worldmap.destination(proc),
              worldmap.player(proc), worldmap.scroll(proc),
              user32.GetDpiForWindow(hwnd) if hasattr(user32, "GetDpiForWindow") else "?"),
          flush=True)


def _bring_into_view(proc: Process, hwnd: int, wx: int, wy: int) -> bool:
    """Scroll until a world position is inside the viewport.

    **Home first**, the engine's own key for centring the view on the player
    (0x004C0423). Almost every journey is to somewhere near where you stand,
    and a player who has pressed the arrow keys -- which scroll this map rather
    than move anything -- may have left the view a whole screen away.

    Then the arrow keys, the engine's scroll controls, with the offset read
    back after each press. One press moves the view 20 pixels (0x004C0444 and
    its three siblings), less than half a square: the first version allowed
    sixteen presses, about six squares, and so said "could not scroll that
    square into view" about the square next to you whenever the view had been
    moved. A press that moves nothing is the edge of the world.
    """
    shape = worldmap.layout(proc)
    if shape is None:
        return False
    require_focus(hwnd)

    def inside(offset, margin: int) -> bool:
        vx, vy = wx - offset[0], wy - offset[1]
        return (margin <= vx < worldmap.VIEW_W - margin
                and margin <= vy < worldmap.VIEW_H - margin)

    offset = worldmap.scroll(proc)
    if offset is None:
        return False
    # A margin, so nothing is clicked on the very rim of the view.
    if inside(offset, VIEW_MARGIN):
        return True
    guarded_tap(hwnd, "home", settle=0.12)

    for _ in range(MAX_SCROLLS):
        offset = worldmap.scroll(proc)
        if offset is None:
            return False
        if inside(offset, VIEW_MARGIN):
            return True
        vx, vy = wx - offset[0], wy - offset[1]
        if vx < VIEW_MARGIN:
            key = "left"
        elif vx >= worldmap.VIEW_W - VIEW_MARGIN:
            key = "right"
        elif vy < VIEW_MARGIN:
            key = "up"
        else:
            key = "down"
        guarded_tap(hwnd, key, settle=0.05)
        if worldmap.scroll(proc) == offset:
            # Did not move: the edge. The viewport shows past the clamp at the
            # edges, so the point may be in view anyway; say which.
            return inside(worldmap.scroll(proc) or offset, 0)
    return False


def standing_on(proc: Process) -> Optional[worldmap.Area]:
    """The place the player's marker is on, or None in open country."""
    index = worldmap.current_area(proc)
    if index is None:
        return None
    table = worldmap.areas(proc)
    return table[index] if 0 <= index < len(table) else None


def enter_here(proc: Process, hwnd: int,
               log_path: Optional[str] = None) -> Tuple[bool, str]:
    """Go into the place the player is standing on, whichever way the engine
    offers.

    There are two ways in and the engine chooses between them on the spot, in
    one dispatch at 0x004C0206. **This cost a real playthrough five minutes of
    silence, and the fault was the mod's.** A place you have travelled to but
    never entered is KNOWN, not VISITED, and the town view is only for VISITED
    places -- so `T` at Klamath is ignored by the engine, correctly, and the
    first version of this refused with "you have not been inside Klamath yet",
    which is true, useless, and reads as a dead end. It is not one: the way in
    is the other branch.

    **Visited, with a picture** -- the town view, opened with the engine's own
    `T` so nothing has to be aimed at.

    **Anything else** -- a click on the player's own marker, which the engine
    routes to the first entrance marked known and walks you straight in. That
    is how anywhere is entered the first time.
    """
    if worldmap.travelling(proc):
        return False, tr("travel.busy", "Not while you are travelling.")
    area = standing_on(proc)
    if area is None:
        return False, tr("travel.nowhere", "You are not at a place.")

    if area.shows_town_map:
        guarded_tap(hwnd, "t", settle=0.2)
        return True, ""

    if not area.enters_directly:
        return False, tr("travel.no_way_in", "There is no way into {place} from here.",
                         place=area.name)

    win = panel(proc)
    if win is None:
        return False, tr("worldmap.closed", "The world map is not open.")

    # The marker has to be on screen to be clicked, and Home is the engine's own
    # key for putting it there. Cheaper and more exact than scrolling by hand,
    # and it is what a sighted player would do.
    here = worldmap.player(proc)
    if here is None:
        return False, tr("travel.unknown_position", "Cannot read where you are.")
    if worldmap.to_screen(proc, here[0], here[1], win.left, win.top) is None:
        guarded_tap(hwnd, "home", settle=0.15)
    where = worldmap.to_screen(proc, here[0], here[1], win.left, win.top)
    if where is None:
        return False, tr("travel.no_marker", "Cannot find your marker on screen.")

    ok, _landed, why = pointer.aim_ui(proc, hwnd, where[0], where[1],
                                      log_path=log_path)
    if not ok:
        return False, why or tr("travel.marker_unreachable",
                                "Could not put the pointer on your marker.")
    guarded_click(hwnd, "left", hold=CLICK_HOLD)
    way = area.first_way_in
    if way is not None and way.name:
        return True, tr("travel.entering_by", "Entering {place}, {way}.",
                        place=area.name, way=way.name)
    return True, tr("travel.entering", "Entering {place}.", place=area.name)


def town_key_explanation(proc: Process) -> Optional[str]:
    """Why `T` did nothing, or None when it is about to do something.

    `T` belongs to the engine and the mod does not press it -- binding it would
    press it twice. But a key that is silently ignored is indistinguishable from
    a mod that has stopped working, and silence is this project's worst failure
    mode. So the key is watched rather than taken: when the engine is going to
    act, this says nothing and the town view reads itself out; when it is not,
    this says which of the engine's conditions failed and what to press instead.
    """
    if worldmap.travelling(proc):
        return tr("travel.busy", "Not while you are travelling.")
    area = standing_on(proc)
    if area is None:
        return tr("travel.town_nowhere", "T shows a town map, and you are not at a place.")
    if area.shows_town_map:
        return None
    if area.enters_directly:
        way = area.first_way_in
        if way is not None and way.name:
            return tr("travel.town_unvisited_by",
                      "You have not been inside {place} yet, so there is no "
                      "town map. Enter goes in, {way}.",
                      place=area.name, way=way.name)
        return tr("travel.town_unvisited",
                  "You have not been inside {place} yet, so there is no town "
                  "map. Enter goes in.", place=area.name)
    return tr("travel.no_town_map", "{place} has no town map.", place=area.name)

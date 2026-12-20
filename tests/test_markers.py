"""Markers: typing a name, handing it to the script, and hearing it back."""

import os
import re
import shutil
import tempfile
import time
import unittest

from fallout2_access.game import markers
from fallout2_access.game.markers import MarkerTyping
from fallout2_access.game.scanner import Scanner, category_name
from fallout2_access.game.worldlog import WorldLog

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def type_in(t: MarkerTyping, text: str) -> None:
    for c in text:
        t.feed(ord(c.upper()) if c.isalpha() else None, c)


class Typing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.t = MarkerTyping()
        self.t.drain(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def begin(self, existing="", token=555):
        self.t.start()
        return self.t.handle("WORLD:markbegin 17488|{}|{}|".format(existing, token))

    def name_file(self, token=555):
        with open(markers.name_file(self.dir, token), encoding="cp1252") as fh:
            return fh.read()

    def test_nothing_is_taken_until_the_key(self):
        self.assertFalse(self.t.feed(73, "i"))

    def test_a_new_marker_is_announced_as_new(self):
        said = self.begin()
        self.assertIn("New marker", said[0])

    def test_a_marked_hex_offers_a_rename(self):
        said = self.begin("to the bar")
        self.assertIn("to the bar", said[0])

    def test_letters_are_read_back_one_at_a_time(self):
        self.begin()
        type_in(self.t, "Ba r")
        self.assertEqual(self.t.drain(None), ["B", "a", "space", "r"])

    def test_letters_before_the_script_answers_are_kept(self):
        self.t.start()
        type_in(self.t, "ba")
        self.assertEqual(self.t.drain(None), [])
        said = self.t.handle("WORLD:markbegin 17488||9|")
        self.assertTrue(said[0].endswith(" ba"))

    def test_an_unanswered_key_lets_go_of_the_keyboard(self):
        self.t.start()
        self.t._started = time.time() - markers.CONFIRM_SECONDS - 1
        self.assertFalse(self.t.feed(73, "i"))

    def test_backspace_says_what_it_took(self):
        self.begin()
        type_in(self.t, "bx")
        self.t.drain(None)
        self.t.feed(markers.BACKSPACE_VK, None)
        self.assertEqual(self.t.drain(None), ["x"])
        self.assertEqual(self.t.text, "b")

    def test_enter_writes_the_name_at_once(self):
        """In the listener's own call, not on the next tick: the script reads
        the file when the same Enter reaches the game."""
        self.begin()
        type_in(self.t, "to the bar")
        self.t.feed(markers.ENTER_VK, None)
        text = self.name_file()
        self.assertIn("ok=1", text)
        self.assertIn("text=to the bar", text)
        self.assertIn("shared=1", text)
        self.assertFalse(self.t.active())

    def test_each_marker_has_its_own_file(self):
        for token, name in ((1, "one"), (2, "two")):
            self.begin(token=token)
            type_in(self.t, name)
            self.t.feed(markers.ENTER_VK, None)
        self.assertIn("text=one", self.name_file(1))
        self.assertIn("text=two", self.name_file(2))

    def test_the_file_goes_once_the_script_has_it(self):
        self.begin()
        type_in(self.t, "x")
        self.t.feed(markers.ENTER_VK, None)
        self.t.handle("WORLD:markplaced 555|x|")
        self.assertFalse(os.path.exists(markers.name_file(self.dir, 555)))

    def test_the_setting_is_written_on_start(self):
        d = tempfile.mkdtemp()
        try:
            stale = markers.name_file(d, 42)
            os.makedirs(os.path.dirname(stale))
            open(stale, "w").close()
            MarkerTyping(shared=False).drain(d)
            with open(markers.settings_path(d)) as fh:
                self.assertIn("shared=0", fh.read())
            self.assertFalse(os.path.exists(stale))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_escape_writes_nothing(self):
        self.begin()
        type_in(self.t, "x")
        self.t.drain(None)
        self.t.feed(markers.ESCAPE_VK, None)
        self.assertEqual(self.t.drain(None), ["Cancelled."])
        self.assertFalse(os.path.exists(markers.name_file(self.dir, 555)))

    def test_a_bar_cannot_get_into_a_name(self):
        self.begin()
        type_in(self.t, "a|b")
        self.t.feed(markers.ENTER_VK, None)
        self.assertIn("text=ab", self.name_file())

    def test_enter_the_listener_missed_still_hands_it_over(self):
        self.begin()
        type_in(self.t, "late")
        self.t.handle("WORLD:markenter|")
        self.assertIn("text=late", self.name_file())

    def test_the_answers(self):
        self.begin()
        self.t.feed(markers.ENTER_VK, None)
        self.assertEqual(self.t.handle("WORLD:markplaced 555|bar door|"),
                         ["Marker placed: bar door."])
        self.begin("bar door")
        self.t.feed(markers.ENTER_VK, None)
        self.assertEqual(self.t.handle("WORLD:markremoved 555|"),
                         ["Marker bar door removed."])
        self.begin()
        self.t.feed(markers.ENTER_VK, None)
        self.assertEqual(self.t.handle("WORLD:markremoved 555|"),
                         ["No name, so no marker."])
        self.assertEqual(self.t.handle("WORLD:marklost 555|"),
                         ["The marker was not saved."])


class TheHexReadout(unittest.TestCase):
    def read(self, line):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "debug.log")
            with open(path, "w") as fh:
                fh.write(line + "\n")
            log = WorldLog(path)
            log.poll()
            return log.last_hex
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_a_marked_door(self):
        h = self.read("WORLD:hex 100 dist 3 : Door|mark:to the bar|roof|")
        self.assertEqual(h.names(), ["Door"])
        self.assertEqual(h.mark, "to the bar")
        self.assertTrue(h.roofed)
        self.assertTrue(h.announce().startswith("Door, to the bar"))

    def test_an_empty_hex_is_its_marker(self):
        h = self.read("WORLD:hex 100 dist 0 : empty|mark:corner|")
        self.assertEqual(h.announce(), "corner")

    def test_with_an_exit(self):
        h = self.read("WORLD:hex 100 dist 0 : empty|exit:Exit to Den|mark:out|")
        self.assertEqual(h.announce(), "Exit to Den, out")

    def test_unmarked_is_unchanged(self):
        h = self.read("WORLD:hex 100 dist 0 : Locker|roof|")
        self.assertEqual(h.mark, "")
        self.assertTrue(h.roofed)


class TheScanner(unittest.TestCase):
    def test_the_fifth_category(self):
        self.assertEqual(category_name(4), "markers")

    def test_none_placed(self):
        said = Scanner().handle("SCAN:none 4|")
        self.assertIn("No markers", said[0])
        self.assertIn("Shift and M", said[0])


class TheScript(unittest.TestCase):
    """The script and this side name the same files and lines."""

    def setUp(self):
        with open(os.path.join(ROOT, "scripts", "gl_world.ssl"), encoding="utf-8") as fh:
            self.src = fh.read()

    def test_the_paths_agree(self):
        self.assertIn('"{}/"'.format(markers.MARKS_DIR), self.src)
        self.assertIn('"{}/{}|settings|shared"'.format(markers.MARKS_DIR, markers.SETTINGS_NAME), self.src)
        self.assertIn('"{}/{}"'.format(markers.MARKS_DIR, markers.MARKERS_NAME), self.src)
        self.assertIn('"mark" + g_mark_token + ".ini|"', self.src)

    def test_the_longest_retry_path_fits(self):
        """sfall refuses a file name of 64 characters or more."""
        tries = int(re.search(r"#define MARK_TRIES\s+\((\d+)\)", self.src).group(1))
        longest = markers.MARKS_DIR + "/" + "./" * tries + "mark2147483647.ini"
        self.assertLessEqual(len(longest), 63)

    def test_typing_hides_keys_from_other_hooks(self):
        self.assertIn("set_sfall_arg(1, 0);", self.src)
        self.assertIn("register_hook_proc(HOOK_KEYPRESS, 0);", self.src)

    def test_every_line_the_script_says_is_handled(self):
        said = set(re.findall(r'"WORLD:(mark\w+)', self.src))
        self.assertEqual(said, {"markbegin", "markenter", "markcancel",
                                "markplaced", "markremoved", "marklost"})
        t = MarkerTyping()
        for name in ("markremoved", "marklost"):
            self.assertTrue(t.handle("WORLD:{} 1|".format(name)), name)

if __name__ == "__main__":
    unittest.main()

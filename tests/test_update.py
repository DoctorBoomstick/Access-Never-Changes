"""The updater: what it asks GitHub, what it says, and what it hands the setup.

The download, the hand-over and the silent install need the frozen program and
a real release, so they are tried by hand. Everything they decide with is here.
"""

import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from fallout2_access import config, update
from fallout2_access.version import VERSION

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def release_json(tag="v9.0.0", name="AccessNeverChanges-9.0.0-setup.exe",
                 size=10, digest=None, **extra):
    asset = {"name": name, "size": size,
             "browser_download_url": "https://example.invalid/" + name}
    if digest:
        asset["digest"] = digest
    data = {"tag_name": tag, "draft": False, "prerelease": False,
            "assets": [{"name": "notes.txt", "browser_download_url": "x"}, asset]}
    data.update(extra)
    return data


class Reply(io.BytesIO):
    def __init__(self, body, headers=None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Spoken:
    def __init__(self):
        self.lines = []

    def speak(self, text, interrupt=True):
        self.lines.append(text)


class Versions(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(update.parse_version("v1.0.4"), (1, 0, 4))
        self.assertEqual(update.parse_version("1.0.0"), (1,))
        self.assertIsNone(update.parse_version("latest"))
        self.assertIsNone(update.parse_version(""))

    def test_newer(self):
        self.assertTrue(update.newer("1.0.10", "1.0.9"))
        self.assertTrue(update.newer("1.1", "1.0.9"))
        self.assertFalse(update.newer("1.0.3", "1.0.3"))
        self.assertFalse(update.newer("1.0", "1.0.0"))
        self.assertFalse(update.newer("1.0.2", "1.0.3"))
        self.assertFalse(update.newer("nonsense", "1.0.3"))


class Releases(unittest.TestCase):
    def test_the_setup_is_found(self):
        r = update.release_from(release_json(digest="sha256:ABC"))
        self.assertEqual(r.version, "9.0.0")
        self.assertTrue(r.url.endswith("AccessNeverChanges-9.0.0-setup.exe"))
        self.assertEqual(r.size, 10)
        self.assertEqual(r.sha256, "abc")

    def test_a_release_without_the_setup(self):
        self.assertIsNone(update.release_from(release_json(name="other.zip")))

    def test_drafts_and_prereleases_never_reach_a_player(self):
        self.assertIsNone(update.release_from(release_json(draft=True)))
        self.assertIsNone(update.release_from(release_json(prerelease=True)))

    def test_an_odd_tag_falls_back_to_the_file_name(self):
        self.assertEqual(update.release_from(release_json(tag="fat-man")).version,
                         "9.0.0")

    def test_offline_is_nothing(self):
        def opener(*a, **k):
            raise OSError("no network")
        self.assertIsNone(update.fetch_latest(opener=opener))

    def test_asks_github(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["agent"] = request.get_header("User-agent")
            return Reply(json.dumps(release_json()).encode())
        self.assertEqual(update.fetch_latest(opener=opener).version, "9.0.0")
        self.assertEqual(seen["url"], update.LATEST_URL)
        self.assertIn(VERSION, seen["agent"])


class Skipping(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "updates.ini")
            self.assertEqual(update.skipped(path), "")
            update.skip("1.0.9", path)
            self.assertEqual(update.skipped(path), "1.0.9")


class Milestones(unittest.TestCase):
    def test_each_quarter_once(self):
        m = update.Milestones()
        said = [m.reached(p) for p in (0, 10, 25, 26, 49, 50, 90, 100)]
        self.assertEqual(said, [None, None, 25, None, None, 50, 75, None])

    def test_a_jump_says_only_the_highest(self):
        m = update.Milestones()
        self.assertEqual(m.reached(80), 75)
        self.assertIsNone(m.reached(99))


class Download(unittest.TestCase):
    body = bytes(range(256)) * 16

    def fetch(self, release):
        spoken = Spoken()
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "setup.exe")
            ok = update.download(release, dest, spoken,
                                 opener=lambda *a, **k: Reply(self.body), chunk=512)
            got = open(dest, "rb").read() if ok else None
        return ok, got, spoken.lines

    def test_whole_and_spoken_in_quarters(self):
        digest = hashlib.sha256(self.body).hexdigest()
        ok, got, lines = self.fetch(update.Release("9", "https://example.invalid/s", len(self.body), digest))
        self.assertTrue(ok)
        self.assertEqual(got, self.body)
        self.assertEqual(lines, ["Downloading, 25 percent.",
                                 "Downloading, 50 percent.",
                                 "Downloading, 75 percent."])

    def test_a_short_download_is_refused(self):
        ok, _, _ = self.fetch(update.Release("9", "https://example.invalid/s", len(self.body) + 1))
        self.assertFalse(ok)

    def test_a_wrong_checksum_is_refused(self):
        ok, _, _ = self.fetch(update.Release("9", "https://example.invalid/s", len(self.body), "0" * 64))
        self.assertFalse(ok)


class Installing(unittest.TestCase):
    def test_what_the_setup_writes_is_said_once(self):
        w = update.InstallWatch()
        said = [w.see(t) for t in ("", "3", "30", "30", "60", "100", "game",
                                    "game")]
        self.assertEqual(said, [None, None, "Installing, 25 percent.", None,
                                "Installing, 50 percent.",
                                "Installing, 75 percent.",
                                "Setting up Fallout 2.", None])
        self.assertFalse(w.attention)
        w.see("attention")
        self.assertTrue(w.attention)

    def test_outcomes(self):
        self.assertIn("1.0.9", update.outcome(0, False, "1.0.9"))
        self.assertIn("install.log", update.outcome(0, True, "1.0.9"))
        self.assertIn("cancelled", update.outcome(5, False, "1.0.9"))
        self.assertIn("did not install", update.outcome(4, False, "1.0.9"))

    def test_the_setup_is_told_where_and_to_report(self):
        params = update.setup_parameters(r"C:\Games\Fallout 2\Access Never Changes",
                                         r"C:\T\progress.txt", r"C:\T\setup.log")
        self.assertIn('/DIR="C:\\Games\\Fallout 2\\Access Never Changes"', params)
        self.assertIn('/PROGRESSFILE="C:\\T\\progress.txt"', params)
        self.assertIn("/VERYSILENT", params)

    def test_the_installer_writes_what_the_helper_reads(self):
        with open(os.path.join(ROOT, "installer", "AccessNeverChanges.iss"),
                  encoding="utf-8") as fh:
            iss = fh.read()
        self.assertIn("{param:PROGRESSFILE|}", iss)
        self.assertIn("CurInstallProgressChanged", iss)
        for word in ("game", "attention"):
            self.assertIn("Report('{}')".format(word), iss)

    def test_the_helper_reads_what_the_mod_passes(self):
        args = update.helper_args("s.exe", "app", "p.txt", "9.0.0", "auto",
                                  "english", 42, ["--launch"])
        self.assertEqual(args[0], update.HELPER_COMMAND)
        spoken = Spoken()
        with mock.patch.object(update, "wait_for_pid") as waited, \
                mock.patch.object(update, "run_setup", return_value=0) as setup, \
                mock.patch.object(update.subprocess, "Popen") as popen, \
                mock.patch.object(update.time, "sleep"):
            update.run_helper(args[1:], speaker_for=lambda prefer: spoken)
        waited.assert_called_once_with(42)
        self.assertEqual(setup.call_args[0][0], "s.exe")
        relaunch = popen.call_args[0][0]
        self.assertEqual(relaunch[1:], ["--launch", "--no-update-check"])
        self.assertEqual(spoken.lines[0], "Installing the update.")
        self.assertIn("9.0.0", spoken.lines[-1])


class Offering(unittest.TestCase):
    def test_never_from_the_repo(self):
        with mock.patch.object(update, "fetch_latest") as fetch:
            self.assertFalse(update.offer(config.defaults(), None, [], "english"))
        fetch.assert_not_called()

    def test_the_setting_turns_it_off(self):
        settings = config.defaults()._replace(check_updates=False)
        with mock.patch.object(update.paths, "frozen", return_value=True), \
                mock.patch.object(update, "fetch_latest") as fetch:
            self.assertFalse(update.offer(settings, None, [], "english"))
        fetch.assert_not_called()

    def _offer(self, version, skipped="", answer=False):
        release = update.Release(version, "u", 1)
        with mock.patch.object(update.paths, "frozen", return_value=True), \
                mock.patch.object(update, "clear_stale"), \
                mock.patch.object(update, "game_running", return_value=False), \
                mock.patch.object(update, "fetch_latest", return_value=release), \
                mock.patch.object(update, "skipped", return_value=skipped), \
                mock.patch.object(update, "skip") as skip, \
                mock.patch.object(update, "ask", return_value=answer) as ask:
            result = update.offer(config.defaults(), None, [], "english")
        return result, ask.called, skip.call_args

    def test_nothing_newer_asks_nothing(self):
        self.assertEqual(self._offer(VERSION), (False, False, None))

    def test_a_skipped_version_asks_nothing(self):
        self.assertEqual(self._offer("99.0.0", skipped="99.0.0"),
                         (False, False, None))

    def test_no_skips_that_version(self):
        result, asked, skip = self._offer("99.0.0")
        self.assertFalse(result)
        self.assertTrue(asked)
        self.assertEqual(skip[0][0], "99.0.0")

    def test_a_running_game_is_left_alone(self):
        with mock.patch.object(update.paths, "frozen", return_value=True), \
                mock.patch.object(update, "clear_stale"), \
                mock.patch.object(update, "game_running", return_value=True), \
                mock.patch.object(update, "fetch_latest") as fetch:
            self.assertFalse(update.offer(config.defaults(), None, [], "english"))
        fetch.assert_not_called()


class Settings(unittest.TestCase):
    def test_on_by_default_and_off_in_the_file(self):
        self.assertTrue(config.defaults().check_updates)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "access.ini")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("[updates]\ncheck = no\n")
            self.assertFalse(config.load(path).check_updates)


if __name__ == "__main__":
    unittest.main()

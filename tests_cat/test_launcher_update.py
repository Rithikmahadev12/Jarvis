"""Headless tests for the launcher's exe self-update (release stamp, extract, swap)."""

import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("jarvis_launcher", ROOT / "launcher" / "jarvis_launcher.py")
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)

RELEASE = {"assets": [{"name": "Jarvis-windows.zip",
                       "updated_at": "2026-12-25T09:00:00Z",
                       "browser_download_url": "https://example.test/Jarvis-windows.zip"}]}


def exe_zip(folder="jarvis-windows/jarvis"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{folder}/Jarvis.exe", b"MZ")
        z.writestr(f"{folder}/_internal/python3.dll", b"x")
        z.writestr(f"{folder}/_internal/sub/readme.txt", b"hi")
    return buf.getvalue()


class Stamp(unittest.TestCase):
    def test_the_asset_time_is_used(self):
        self.assertEqual(launcher.release_stamp(RELEASE), "2026-12-25T09:00:00Z")

    def test_a_release_with_no_exe_says_nothing(self):
        self.assertEqual(launcher.release_stamp({"assets": []}), "")

    def test_a_newer_stamp_is_newer_and_the_same_is_not(self):
        self.assertTrue(launcher.exe_is_newer("2026-12-25T09:00:00Z", "2026-12-24T09:00:00Z"))
        self.assertFalse(launcher.exe_is_newer("2026-12-25T09:00:00Z", "2026-12-25T09:00:00Z"))
        self.assertTrue(launcher.exe_is_newer("2026-12-25T09:00:00Z", ""))


class Extract(unittest.TestCase):
    def test_the_exe_folder_is_found_in_the_nested_zip(self):
        names = ["jarvis-windows/", "jarvis-windows/jarvis/", "jarvis-windows/jarvis/Jarvis.exe"]
        self.assertEqual(launcher.exe_dir_in_zip(names), "jarvis-windows/jarvis")

    def test_a_flat_zip_has_it_at_the_root(self):
        self.assertEqual(launcher.exe_dir_in_zip(["Jarvis.exe", "_internal/a.dll"]), "")

    def test_it_unpacks_the_folder_contents_not_the_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "exe-next"
            self.assertTrue(launcher.extract_exe(exe_zip(), dest))
            self.assertTrue((dest / "Jarvis.exe").exists())
            self.assertTrue((dest / "_internal" / "sub" / "readme.txt").exists())
            self.assertFalse((dest / "jarvis-windows").exists())

    def test_a_zip_with_no_exe_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("notes.txt", b"nope")
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(launcher.extract_exe(buf.getvalue(), Path(d) / "exe-next"))


class Update(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self._old = (launcher.EXE_NEXT, launcher.EXE_STAMP, launcher.get)
        launcher.EXE_NEXT = d / "exe-next"
        launcher.EXE_STAMP = d / "exe-stamp.txt"
        self.calls = []

    def tearDown(self):
        launcher.EXE_NEXT, launcher.EXE_STAMP, launcher.get = self._old
        self.dir.cleanup()

    def _get(self, release=RELEASE, blob=None):
        blob = exe_zip() if blob is None else blob

        def get(url, token, accept="*/*"):
            self.calls.append(url)
            if "releases/tags" in url:
                return json.dumps(release).encode("utf-8")
            return blob
        return get

    def test_an_unchanged_release_downloads_nothing(self):
        launcher.EXE_STAMP.write_text("2026-12-25T09:00:00Z")
        launcher.get = self._get()
        self.assertFalse(launcher.exe_update({"repo": "r", "token": ""}))
        self.assertEqual(len(self.calls), 1)                  # the release query only

    def test_a_newer_release_downloads_once_and_stamps(self):
        launcher.get = self._get()
        self.assertTrue(launcher.exe_update({"repo": "r", "token": ""}))
        self.assertEqual(len(self.calls), 2)
        self.assertTrue((launcher.EXE_NEXT / "Jarvis.exe").exists())
        self.assertEqual(launcher.EXE_STAMP.read_text().strip(), "2026-12-25T09:00:00Z")
        self.calls.clear()
        self.assertTrue(launcher.exe_update({"repo": "r", "token": ""}))
        self.assertEqual(len(self.calls), 1)                  # nothing downloaded the second time

    def test_a_bad_zip_leaves_no_stamp(self):
        launcher.get = self._get(blob=exe_zip().replace(b"PK", b"XX", 1))
        self.assertFalse(launcher.exe_update({"repo": "r", "token": ""}))
        self.assertFalse(launcher.EXE_STAMP.exists())


class Swap(unittest.TestCase):
    def test_the_script_frees_the_folder_and_survives_a_failed_move(self):
        script = launcher.swap_script(r"C:\apps\jarvis", r"C:\x\exe-next", 4242)
        self.assertIn("Stop-Process", script)
        self.assertLess(script.index("Stop-Process"), script.index("Move-Item"))
        self.assertIn("swap.log", script)
        self.assertIn(r"'C:\apps\jarvis\'", script)

    def test_the_script_waits_for_the_pid_and_moves_both_folders(self):
        script = launcher.swap_script(r"C:\apps\jarvis", r"C:\x\exe-next", 4242)
        self.assertIn("-Id 4242", script)
        self.assertIn(r"Move-Item -LiteralPath 'C:\apps\jarvis'", script)
        self.assertIn(r"Move-Item -LiteralPath 'C:\x\exe-next' -Destination 'C:\apps\jarvis'", script)
        self.assertIn("Start-Process", script)


if __name__ == "__main__":
    unittest.main()

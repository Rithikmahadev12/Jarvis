"""The bundled island must be started in place, and a failed start must say why."""
import unittest
from unittest import mock

from jarvis_cat import openpixel


class IslandLaunchTests(unittest.TestCase):
    def test_it_is_told_not_to_install_itself(self):
        bridge = openpixel.Bridge()
        with mock.patch.object(bridge, "reachable", side_effect=[False, True]), \
             mock.patch.object(bridge, "find_exe", return_value="JarvisPixel.exe"), \
             mock.patch.object(openpixel.subprocess, "Popen") as popen, \
             mock.patch.object(openpixel.time, "sleep"):
            self.assertTrue(bridge.ensure_running())
        self.assertEqual(popen.call_args[0][0], ["JarvisPixel.exe", "--no-install"])

    def test_an_island_that_quits_is_named_in_the_error(self):
        bridge = openpixel.Bridge()
        with mock.patch.object(bridge, "reachable", return_value=False), \
             mock.patch.object(bridge, "find_exe", return_value="JarvisPixel.exe"), \
             mock.patch.object(openpixel.subprocess, "Popen") as popen, \
             mock.patch.object(openpixel, "LAUNCH_GRACE", 0.0):
            popen.return_value.poll.return_value = 0
            self.assertFalse(bridge.ensure_running())
        self.assertIn("exited with code 0", bridge.last_error)


if __name__ == "__main__":
    unittest.main()

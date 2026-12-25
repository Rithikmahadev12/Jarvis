"""The exe must never settle on a host that has no /api/chat."""
import unittest
from unittest import mock

from jarvis_cat import config

WRONG = "https://mcujarvis.onrender.com"
RIGHT = "https://jarvis-6tig.onrender.com"


class ResolveTests(unittest.TestCase):
    def run_resolve(self, status, health=lambda url: True):
        with mock.patch.object(config, "url_candidates", return_value=[WRONG, RIGHT]), \
             mock.patch.object(config, "brain_status", side_effect=status), \
             mock.patch.object(config, "probe_url", side_effect=health), \
             mock.patch.object(config, "remember_url") as remember:
            return config.resolve_url({"server_url": WRONG}), remember

    def test_a_slow_right_host_wins_on_the_second_try(self):
        def status(url, timeout=4.0):
            if url == WRONG:
                return "wrong"
            return "ok" if timeout > 30 else "silent"
        url, remember = self.run_resolve(status)
        self.assertEqual(url, RIGHT)
        remember.assert_called_once_with(RIGHT)

    def test_a_404_host_is_never_the_fallback_or_remembered(self):
        def status(url, timeout=4.0):
            return "wrong" if url == WRONG else "silent"
        url, remember = self.run_resolve(status, health=lambda u: u == WRONG)
        self.assertEqual(url, RIGHT)
        remember.assert_not_called()


if __name__ == "__main__":
    unittest.main()

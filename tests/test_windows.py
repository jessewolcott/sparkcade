"""Game window and ops window tests.

The Unity player refuses to run in another page's frame, so the game runs as the
top-level page of its own Chromium window and the ops menu is a second window.
Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))

import server  # noqa: E402

WEB = Path(ROOT, "rootfs", "opt", "sparkcade", "web")


def fake_proc(root, procs):
    """procs: {pid: [argv...]} written as /proc/<pid>/cmdline."""
    for pid, argv in procs.items():
        d = Path(root, str(pid))
        d.mkdir()
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    return Path(root)


class BrowserPidTest(unittest.TestCase):
    def test_finds_the_main_process_of_the_game_profile(self):
        with tempfile.TemporaryDirectory() as t:
            proc = fake_proc(t, {
                100: ["/usr/lib/chromium/chromium", "--user-data-dir=/var/lib/sparkcade/chromium-ops", "--app=http://127.0.0.1:8080/"],
                200: ["/usr/lib/chromium/chromium", "--type=renderer", "--user-data-dir=/var/lib/sparkcade/chromium"],
                300: ["/usr/lib/chromium/chromium", "--user-data-dir=/var/lib/sparkcade/chromium", "--app=http://127.0.0.1:8080/play"],
                400: ["/usr/lib/chromium/chromium", "--type=gpu-process", "--user-data-dir=/var/lib/sparkcade/chromium"],
            })
            self.assertEqual(server.browser_pid("/var/lib/sparkcade/chromium", proc), 300)
            self.assertEqual(server.browser_pid("/var/lib/sparkcade/chromium-ops", proc), 100)
            self.assertIsNone(server.browser_pid("/var/lib/sparkcade/other", proc))

    def test_restart_game_window_signals_only_the_game_browser(self):
        bus = server.Bus()
        q = bus.subscribe()
        with mock.patch.object(server, "browser_pid", return_value=300) as bp, \
                mock.patch.object(server.os, "kill", create=True) as kill:
            server.restart_game_window(bus)
        self.assertEqual(bp.call_args[0][0], server.STATE_DIR / "chromium")
        kill.assert_called_once_with(300, server.signal.SIGTERM)
        self.assertEqual(q.get_nowait()[0], "reload")

    def test_no_game_browser_running_is_fine(self):
        with mock.patch.object(server, "browser_pid", return_value=None), \
                mock.patch.object(server.os, "kill", create=True) as kill:
            server.restart_game_window(server.Bus())
        kill.assert_not_called()


class OpsWindowTest(unittest.TestCase):
    def test_opening_and_closing_switches_workspaces(self):
        calls = []
        cfg = mock.Mock()
        cfg.get.return_value = {"operator": {"pin": ""}}
        ops = server.Ops(cfg, server.Bus())
        with mock.patch.object(server, "sway", side_effect=lambda *a: calls.append(a) or True):
            ops.toggle()   # key held: open
            ops.toggle()   # held again: close
        self.assertEqual(calls[0], ("workspace", "ops"))
        self.assertIn(("workspace", "game"), calls[1:])

    def test_ops_page_title_matches_the_sway_rule(self):
        # sway.conf moves the window titled exactly "SparkCade Operator" to the ops workspace.
        sway_conf = Path(ROOT, "rootfs", "opt", "sparkcade", "sway.conf").read_text()
        self.assertIn('[title="^SparkCade Operator$"]', sway_conf)
        self.assertIn("<title>SparkCade Operator</title>", (WEB / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("<iframe", (WEB / "index.html").read_text(encoding="utf-8"))

    def test_play_page_opens_the_player_top_level(self):
        play = (WEB / "play.html").read_text(encoding="utf-8")
        self.assertIn("location.replace(st.game.frame_url)", play)
        self.assertNotIn("<iframe", play)


if __name__ == "__main__":
    unittest.main()

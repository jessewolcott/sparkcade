"""sparkcade.conf tests: parsing, validation, and what gets written (into a temporary root).

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))

import apply_conf  # noqa: E402

EXAMPLE = Path(ROOT, "rootfs", "opt", "sparkcade", "sparkcade.conf.example").read_text(encoding="utf-8")
DEFAULT_GAME = {"id": "0848f937-4cfe-4137-a614-cbac2d6331be", "title": "LỘN XỘN (lonxon)"}

FULL = """\ufeff[system]\r
hostname = Cab-07\r
timezone = America/Chicago\r
admin_password = s3cret#pass%word\r
[wifi]\r
ssid = Arcade Floor\r
password = p@ss word #1\r
hidden = yes\r
[ethernet]\r
mode = static\r
address = 192.168.50.20/24\r
gateway = 192.168.50.1\r
dns = 1.1.1.1 8.8.8.8\r
[game]\r
link = https://play.unity.com/en/games/11111111-2222-4333-8444-555555555555/space-race\r
[operator]\r
key = btn_start\r
hold_ms = 1500\r
pin = 4321\r
[display]\r
orientation = 90\r
volume = 55\r
"""


def plan(text):
    return apply_conf.plan(apply_conf.read_conf(text), DEFAULT_GAME)


class PlanTest(unittest.TestCase):
    def test_shipped_example_is_valid_and_changes_little(self):
        p = plan(EXAMPLE)
        self.assertEqual(p["errors"], [])
        self.assertNotIn("admin_password", p)
        self.assertNotIn("wifi", p)
        self.assertIsNone(p["ethernet"])  # dhcp
        self.assertEqual(p["config"]["game"], DEFAULT_GAME)  # keeps the real title
        self.assertEqual(p["config"]["operator"], {"key": "KEY_F9", "hold_ms": 1000})

    def test_full_file_with_crlf_and_bom(self):
        p = plan(FULL)
        self.assertEqual(p["errors"], [])
        self.assertEqual(p["hostname"], "cab-07")
        self.assertEqual(p["admin_password"], "s3cret#pass%word")  # '#' and '%' kept literally
        self.assertEqual(p["wifi"], {"ssid": "Arcade Floor", "password": "p@ss word #1", "hidden": True})
        self.assertEqual(p["ethernet"], {"address": "192.168.50.20/24", "gateway": "192.168.50.1",
                                         "dns": ["1.1.1.1", "8.8.8.8"]})
        self.assertEqual(p["config"]["game"], {"id": "11111111-2222-4333-8444-555555555555", "title": "Space Race"})
        self.assertEqual(p["config"]["operator"], {"key": "BTN_START", "hold_ms": 1500, "pin": "4321"})
        self.assertEqual(p["config"]["display"], {"orientation": 90})
        self.assertEqual(p["config"]["sound"], {"volume": 55})

    def test_bad_values_are_all_reported(self):
        p = plan("[system]\nhostname = bad_name!\ntimezone = ../../etc/passwd\nadmin_password = short\n"
                 "[wifi]\nssid = Cafe\npassword = 123\n[ethernet]\nmode = static\naddress = 10.0.0.5\n"
                 "[game]\nlink = https://example.com/nothing\n[operator]\nkey = F9\npin = 12\n"
                 "[display]\norientation = 45\nvolume = 150\n")
        self.assertEqual(len(p["errors"]), 10, p["errors"])

    def test_not_an_ini_file(self):
        with self.assertRaises(apply_conf.ConfError):
            apply_conf.read_conf("hostname = x\n")


@unittest.skipUnless(os.name == "posix", "writes a Linux root (symlinks, file modes)")
class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "etc").mkdir()
        (self.root / "etc/hosts").write_text("127.0.0.1\tlocalhost\n127.0.1.1\tsparkcade\n")
        (self.root / "usr/share/zoneinfo/America").mkdir(parents=True)
        (self.root / "usr/share/zoneinfo/America/Chicago").write_text("tz")
        state = self.root / "var/lib/sparkcade"
        state.mkdir(parents=True)
        (state / "config.json").write_text(json.dumps({"games": [DEFAULT_GAME], "sound": {"volume": 80},
                                                       "rgb": {"keep": True}}))

    def tearDown(self):
        self.tmp.cleanup()

    def apply(self, text):
        p = plan(text)
        p.pop("admin_password", None)  # chpasswd is not run in tests
        apply_conf.apply(p, self.root, log=lambda *_: None)

    def test_writes_everything(self):
        self.apply(FULL)
        r = self.root
        self.assertEqual((r / "etc/hostname").read_text(), "cab-07\n")
        self.assertIn("127.0.1.1\tcab-07", (r / "etc/hosts").read_text())
        self.assertNotIn("sparkcade", (r / "etc/hosts").read_text())
        self.assertEqual(os.readlink(r / "etc/localtime"), "/usr/share/zoneinfo/America/Chicago")
        wifi = (r / "etc/NetworkManager/system-connections/sparkcade-wifi.nmconnection").read_text()
        self.assertIn("ssid=Arcade Floor", wifi)
        self.assertIn("psk=p@ss word #1", wifi)
        self.assertIn("hidden=true", wifi)
        eth = (r / "etc/NetworkManager/system-connections/sparkcade-ethernet.nmconnection").read_text()
        self.assertIn("address1=192.168.50.20/24,192.168.50.1", eth)
        self.assertIn("dns=1.1.1.1;8.8.8.8;", eth)
        if os.name == "posix":
            self.assertEqual(os.stat(r / "etc/NetworkManager/system-connections/sparkcade-wifi.nmconnection").st_mode & 0o777, 0o600)
        cfg = json.loads((r / "var/lib/sparkcade/config.json").read_text())
        self.assertEqual(cfg["game"]["id"], "11111111-2222-4333-8444-555555555555")
        self.assertEqual([g["id"] for g in cfg["games"]], ["11111111-2222-4333-8444-555555555555", DEFAULT_GAME["id"]])
        self.assertEqual(cfg["operator"]["pin"], "4321")
        self.assertEqual(cfg["sound"]["volume"], 55)
        self.assertEqual(cfg["rgb"], {"keep": True})  # untouched settings stay

    def test_dhcp_removes_static_ethernet(self):
        self.apply(FULL)
        self.apply(EXAMPLE)
        self.assertFalse((self.root / "etc/NetworkManager/system-connections/sparkcade-ethernet.nmconnection").exists())
        # Wi-Fi is left alone when the file names no network
        self.assertTrue((self.root / "etc/NetworkManager/system-connections/sparkcade-wifi.nmconnection").exists())


class RunTest(unittest.TestCase):
    def test_scrub_keeps_everything_but_the_password(self):
        out = apply_conf.scrub(FULL)
        self.assertIn("admin_password =\r\n", out)
        self.assertNotIn("s3cret", out)
        self.assertEqual(out.replace("admin_password =", ""), FULL.replace("admin_password = s3cret#pass%word", ""))

    def test_unchanged_file_is_not_applied_again(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            conf = root / "sparkcade.conf"
            conf.write_text(EXAMPLE)
            with mock.patch.object(apply_conf, "apply") as ap:
                self.assertEqual(apply_conf.run(conf, root=root), 0)
                self.assertEqual(apply_conf.run(conf, root=root), 0)
                self.assertEqual(ap.call_count, 1)
                conf.write_text(EXAMPLE.replace("volume = 80", "volume = 60"))
                apply_conf.run(conf, root=root)
                self.assertEqual(ap.call_count, 2)

    def test_scrubbed_file_counts_as_applied(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            conf = root / "sparkcade.conf"
            conf.write_bytes(FULL.encode("utf-8"))
            with mock.patch.object(apply_conf, "apply") as ap:
                apply_conf.run(conf, do_scrub=True, root=root)
                self.assertNotIn(b"s3cret", conf.read_bytes())
                apply_conf.run(conf, do_scrub=True, root=root)
                self.assertEqual(ap.call_count, 1)

    def test_errors_change_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "sparkcade.conf"
            conf.write_text("[display]\nvolume = loud\n")
            with mock.patch.object(apply_conf, "apply") as ap:
                self.assertEqual(apply_conf.run(conf, root=Path(d)), 1)
                ap.assert_not_called()


if __name__ == "__main__":
    unittest.main()

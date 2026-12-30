"""Network toolkit tests: nmcli parsing, input validation and the commands sent.

Run from the repository root:  python3 -m unittest discover -s tests -v
No NetworkManager needed: nmcli is faked.
"""
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))

import network  # noqa: E402

UUID = "3b1c2a4e-5f60-4d7e-8a9b-0c1d2e3f4a5b"
WIFI_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


class FakeNmcli:
    """Answers nmcli calls from a table of argument tuples; records every call."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(argv[1:])
        out = ""
        for key, val in self.answers.items():
            if tuple(argv[1:1 + len(key)]) == key:
                out = val
                break
        if isinstance(out, Exception):
            return subprocess.CompletedProcess(argv, 10, "", f"Error: {out}")
        return subprocess.CompletedProcess(argv, 0, out, "")


class NetTestCase(unittest.TestCase):
    def fake(self, answers=None):
        f = FakeNmcli(answers)
        p1 = mock.patch.object(network, "RUN", f)
        p2 = mock.patch.object(network, "available", lambda: True)
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)
        return f


class ParsingTest(unittest.TestCase):
    def test_terse_split_unescapes_colons(self):
        self.assertEqual(network.split_terse(r"wlan0:wifi:connected:Cafe\: Free"),
                         ["wlan0", "wifi", "connected", "Cafe: Free"])
        self.assertEqual(network.split_terse(r"a\\b:c"), [r"a\b", "c"])

    def test_fields_groups_numbered_keys(self):
        f = network.fields("IP4.ADDRESS[1]:10.0.2.15/24\nIP4.DNS[1]:10.0.2.3\nIP4.DNS[2]:1.1.1.1\n"
                           "GENERAL.HWADDR:52\\:54\\:00\\:12\\:34\\:56\nIP4.GATEWAY:--\n")
        self.assertEqual(f["IP4.ADDRESS"], ["10.0.2.15/24"])
        self.assertEqual(f["IP4.DNS"], ["10.0.2.3", "1.1.1.1"])
        self.assertEqual(f["GENERAL.HWADDR"], ["52:54:00:12:34:56"])
        self.assertNotIn("IP4.GATEWAY", f)


class Ipv4SettingsTest(unittest.TestCase):
    def test_dhcp_clears_static_values(self):
        self.assertEqual(network.parse_ipv4_settings("auto"),
                         ["ipv4.method", "auto", "ipv4.addresses", "", "ipv4.gateway", "", "ipv4.dns", ""])

    def test_static(self):
        self.assertEqual(network.parse_ipv4_settings("manual", "192.168.1.50/24", "192.168.1.1", "1.1.1.1, 8.8.8.8"),
                         ["ipv4.method", "manual", "ipv4.addresses", "192.168.1.50/24",
                          "ipv4.gateway", "192.168.1.1", "ipv4.dns", "1.1.1.1,8.8.8.8"])

    def test_rejects_bad_input(self):
        bad = [("manual", "192.168.1.50", "", ""),          # no prefix
               ("manual", "192.168.1.300/24", "", ""),
               ("manual", "192.168.1.0/24", "", ""),        # network address
               ("manual", "192.168.1.50/24", "10.0.0.1", ""),  # gateway outside subnet
               ("manual", "192.168.1.50/24", "", "dns.example"),
               ("manual", "192.168.1.50/24; reboot", "", ""),
               ("static", "", "", "")]
        for args in bad:
            with self.subTest(args=args), self.assertRaises(network.NetError):
                network.parse_ipv4_settings(*args)


class StatusTest(NetTestCase):
    def test_status_lists_ethernet_and_wifi_only(self):
        self.fake({
            ("-t", "-f", "STATE,CONNECTIVITY,WIFI-HW,WIFI", "general"): "connected:full:enabled:enabled\n",
            ("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"):
                "enp1s0:ethernet:connected:Wired connection 1\nwlan0:wifi:disconnected:--\nlo:loopback:connected (externally):lo\n",
            ("-t", "-f", "GENERAL.HWADDR,GENERAL.CON-UUID,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS", "device", "show", "enp1s0"):
                f"GENERAL.HWADDR:52\\:54\\:00\\:12\\:34\\:56\nGENERAL.CON-UUID:{UUID}\nIP4.ADDRESS[1]:10.0.2.15/24\n"
                "IP4.GATEWAY:10.0.2.2\nIP4.DNS[1]:10.0.2.3\n",
            ("-t", "-f", "GENERAL.HWADDR,GENERAL.CON-UUID,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS", "device", "show", "wlan0"):
                "GENERAL.HWADDR:AA\\:BB\\:CC\\:DD\\:EE\\:FF\nGENERAL.CON-UUID:\n",
            ("-t", "-f", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns", "connection", "show", UUID):
                "ipv4.method:auto\nipv4.addresses:\nipv4.gateway:--\nipv4.dns:\n",
            ("-t", "-f", "NAME,UUID,TYPE", "connection"):
                f"Wired connection 1:{UUID}:802-3-ethernet\nCafe:{WIFI_UUID}:802-11-wireless\n",
        })
        st = network.status()
        self.assertTrue(st["available"])
        self.assertEqual(st["connectivity"], "full")
        self.assertEqual([d["device"] for d in st["devices"]], ["enp1s0", "wlan0"])
        eth = st["devices"][0]
        self.assertEqual((eth["addresses"], eth["gateway"], eth["dns"], eth["method"]),
                         (["10.0.2.15/24"], "10.0.2.2", ["10.0.2.3"], "auto"))
        self.assertEqual(st["devices"][1]["connection"], "")
        self.assertEqual(st["saved_wifi"], [{"name": "Cafe", "uuid": WIFI_UUID}])

    def test_without_networkmanager(self):
        with mock.patch.object(network, "available", lambda: False):
            self.assertEqual(network.status()["available"], False)


class WifiTest(NetTestCase):
    def test_scan_dedupes_and_sorts(self):
        self.fake({("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"):
                   " :Cafe:40:WPA2\n :Cafe:70:WPA2\n*:Home:55:WPA2 WPA3\n ::90:WPA2\n :Open Net:30:\n"})
        nets = network.wifi_scan()
        self.assertEqual([n["ssid"] for n in nets], ["Home", "Cafe", "Open Net"])
        self.assertTrue(nets[0]["in_use"])
        self.assertEqual(nets[1]["signal"], 70)
        self.assertFalse(nets[2]["secure"])

    def test_connect_builds_argument_list(self):
        f = self.fake()
        network.wifi_connect("Cafe; rm -rf /", "pa$$ word!", hidden=True)
        self.assertEqual(f.calls[-1], ["--wait", "45", "device", "wifi", "connect", "Cafe; rm -rf /",
                                       "password", "pa$$ word!", "hidden", "yes"])

    def test_open_network_has_no_password_argument(self):
        f = self.fake()
        network.wifi_connect("Open Net")
        self.assertNotIn("password", f.calls[-1])

    def test_connect_validation(self):
        self.fake()
        for ssid, pw in [("", ""), ("x" * 33, ""), ("Cafe", "short")]:
            with self.subTest(ssid=ssid, pw=pw), self.assertRaises(network.NetError):
                network.wifi_connect(ssid, pw)

    def test_nmcli_error_message_reaches_the_operator(self):
        self.fake({("--wait",): Exception("Secrets were required, but not provided.")})
        with self.assertRaisesRegex(network.NetError, "^Secrets were required"):
            network.wifi_connect("Cafe", "wrongpassword")

    def test_forget_needs_a_uuid(self):
        f = self.fake()
        network.forget(WIFI_UUID)
        self.assertEqual(f.calls[-1], ["connection", "delete", "uuid", WIFI_UUID])
        with self.assertRaises(network.NetError):
            network.forget("Cafe")


class WiredTest(NetTestCase):
    SHOW = ("-t", "-f", "GENERAL.CON-UUID", "device", "show")

    def test_set_static_then_reactivate(self):
        f = self.fake({self.SHOW: f"GENERAL.CON-UUID:{UUID}\n"})
        network.set_ipv4("enp1s0", "manual", "192.168.1.50/24", "192.168.1.1", "1.1.1.1")
        self.assertEqual(f.calls[-2], ["connection", "modify", "uuid", UUID, "ipv4.method", "manual",
                                       "ipv4.addresses", "192.168.1.50/24", "ipv4.gateway", "192.168.1.1",
                                       "ipv4.dns", "1.1.1.1"])
        self.assertEqual(f.calls[-1], ["--wait", "30", "connection", "up", "uuid", UUID])

    def test_reconnect_disconnected_adapter(self):
        f = self.fake({self.SHOW: "GENERAL.CON-UUID:\n"})
        network.reconnect("enp1s0")
        self.assertEqual(f.calls[-1], ["--wait", "30", "device", "connect", "enp1s0"])

    def test_device_name_validation(self):
        self.fake()
        for dev in ["", "eth0 down", "../x", "a" * 16]:
            with self.subTest(dev=dev), self.assertRaises(network.NetError):
                network.reconnect(dev)


if __name__ == "__main__":
    unittest.main()

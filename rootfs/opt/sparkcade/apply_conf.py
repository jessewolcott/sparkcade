#!/usr/bin/env python3
"""Apply sparkcade.conf (the settings file on the stick's SPARKCADE partition). Run as root.

    apply_conf.py FILE [--force] [--scrub] [--root DIR]
    apply_conf.py --from-label SPARKCADE [--force]      (live USB, at boot)

* The auto-install stick runs it once from late.sh (--force --scrub, --root /target is not
  needed: it runs inside the new system).
* A live USB runs it at every boot (sparkcade-conf.service); it only applies a file that
  changed since the last time, so changes made in the ops menu are kept otherwise.

Network settings are written as NetworkManager keyfiles, so this works whether or not
NetworkManager is running (for example inside the installer). Standard library only.
"""
import argparse
import configparser
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import network  # noqa: E402  (shared IPv4 validation)

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
HOSTNAME_RE = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
KEY_RE = re.compile(r"^(KEY|BTN)_[A-Z0-9_]+$")
ADMIN_USER = "sparkadmin"
KIOSK_USER = "kiosk"
# Fixed ids, so applying again replaces our connection instead of adding another.
WIFI_UUID = str(uuid.uuid5(uuid.NAMESPACE_URL, "sparkcade:wifi"))
ETH_UUID = str(uuid.uuid5(uuid.NAMESPACE_URL, "sparkcade:ethernet"))


class ConfError(ValueError):
    pass


# --------------------------------------------------------------------------- reading
def read_conf(text):
    """Parse the settings file. Values are taken literally (no inline comments, no %)."""
    cp = configparser.ConfigParser(interpolation=None, comment_prefixes=("#", ";"),
                                   inline_comment_prefixes=None, strict=False)
    try:
        cp.read_string(text.lstrip("\ufeff"))  # Notepad may add a byte order mark
    except configparser.Error as e:
        raise ConfError(f"sparkcade.conf is not valid: {e}") from None
    return {s: {k: v.strip() for k, v in cp.items(s)} for s in cp.sections()}


def get(conf, section, key):
    return conf.get(section, {}).get(key, "").strip()


def yes(value):
    return value.strip().lower() in ("yes", "true", "1", "on")


# --------------------------------------------------------------------------- planning
def plan(conf, default_game=None):
    """Validate everything first, so a bad value changes nothing. Returns the changes to make."""
    p = {"errors": []}

    def err(msg):
        p["errors"].append(msg)

    host = get(conf, "system", "hostname")
    if host:
        if HOSTNAME_RE.match(host):
            p["hostname"] = host.lower()
        else:
            err(f"hostname '{host}': use letters, digits and '-' (up to 63)")
    tz = get(conf, "system", "timezone")
    if tz:
        if re.fullmatch(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*", tz) and ".." not in tz:
            p["timezone"] = tz
        else:
            err(f"timezone '{tz}' is not a time zone name like America/New_York")
    pw = get(conf, "system", "admin_password")
    if pw:
        if len(pw) >= 8 and "\n" not in pw and ":" not in pw:
            p["admin_password"] = pw
        else:
            err("admin_password must be 8 characters or more (and contain no ':')")

    ssid = get(conf, "wifi", "ssid")
    if ssid:
        try:
            p["wifi"] = {"ssid": network.check_ssid(ssid), "password": network.check_password(get(conf, "wifi", "password")),
                         "hidden": yes(get(conf, "wifi", "hidden"))}
        except network.NetError as e:
            err(f"wifi: {e}")

    mode = get(conf, "ethernet", "mode").lower() or "dhcp"
    if mode == "static":
        try:
            args = network.parse_ipv4_settings("manual", get(conf, "ethernet", "address"),
                                               get(conf, "ethernet", "gateway"), get(conf, "ethernet", "dns"))
            v = dict(zip(args[::2], args[1::2]))
            p["ethernet"] = {"address": v["ipv4.addresses"], "gateway": v["ipv4.gateway"],
                             "dns": [d for d in v["ipv4.dns"].split(",") if d]}
        except network.NetError as e:
            err(f"ethernet: {e}")
    elif mode == "dhcp":
        p["ethernet"] = None  # remove a static connection made earlier
    else:
        err(f"ethernet mode '{mode}': use dhcp or static")

    cfg = {}
    link = get(conf, "game", "link")
    if link:
        m = UUID_RE.search(link)
        if not m:
            err(f"game link '{link}' has no game ID in it")
        else:
            gid = m.group(0).lower()
            if default_game and default_game.get("id") == gid:
                title = default_game.get("title")
            else:
                slug = re.search(re.escape(gid) + r"/([A-Za-z0-9-]+)", link, re.I)
                title = slug.group(1).replace("-", " ").strip().title() if slug and slug.group(1) != "game" else "Game"
            cfg["game"] = {"id": gid, "title": title}
    op = {}
    key = get(conf, "operator", "key").upper()
    if key:
        if KEY_RE.match(key):
            op["key"] = key
        else:
            err(f"operator key '{key}' must look like KEY_F9 or BTN_START")
    hold = get(conf, "operator", "hold_ms")
    if hold:
        if hold.isdigit() and int(hold) <= 10000:
            op["hold_ms"] = int(hold)
        else:
            err("operator hold_ms must be a number of milliseconds, 0 to 10000")
    pin = get(conf, "operator", "pin")
    if pin:
        if re.fullmatch(r"\d{4,8}", pin):
            op["pin"] = pin
        else:
            err("operator pin must be 4 to 8 digits")
    if op:
        cfg["operator"] = op
    o = get(conf, "display", "orientation")
    if o:
        if o in ("0", "90", "180", "270"):
            cfg["display"] = {"orientation": int(o)}
        else:
            err("display orientation must be 0, 90, 180 or 270")
    vol = get(conf, "display", "volume")
    if vol:
        if vol.isdigit() and int(vol) <= 100:
            cfg["sound"] = {"volume": int(vol)}
        else:
            err("display volume must be 0 to 100")
    p["config"] = cfg
    return p


# --------------------------------------------------------------------------- applying
def wifi_keyfile(w):
    lines = ["[connection]", "id=SparkCade Wi-Fi", f"uuid={WIFI_UUID}", "type=wifi", "autoconnect=true",
             "autoconnect-priority=5", "", "[wifi]", "mode=infrastructure", f"ssid={w['ssid']}"]
    if w["hidden"]:
        lines.append("hidden=true")
    if w["password"]:
        lines += ["", "[wifi-security]", "key-mgmt=wpa-psk", f"psk={w['password']}"]
    lines += ["", "[ipv4]", "method=auto", "", "[ipv6]", "method=auto", ""]
    return "\n".join(lines)


def ethernet_keyfile(e):
    addr = e["address"] + (f",{e['gateway']}" if e["gateway"] else "")
    lines = ["[connection]", "id=SparkCade Ethernet", f"uuid={ETH_UUID}", "type=ethernet", "autoconnect=true",
             "autoconnect-priority=10", "", "[ethernet]", "", "[ipv4]", "method=manual", f"address1={addr}"]
    if e["dns"]:
        lines.append("dns=" + ";".join(e["dns"]) + ";")
    lines += ["", "[ipv6]", "method=auto", ""]
    return "\n".join(lines)


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def deep_merge(base, patch):
    out = dict(base)
    for k, v in patch.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def apply(p, root=Path("/"), log=print):
    nm = root / "etc/NetworkManager/system-connections"
    if "hostname" in p:
        (root / "etc/hostname").write_text(p["hostname"] + "\n")
        hosts = root / "etc/hosts"
        text = hosts.read_text() if hosts.exists() else "127.0.0.1\tlocalhost\n"
        line = f"127.0.1.1\t{p['hostname']}"
        text = re.sub(r"(?m)^127\.0\.1\.1\s.*$", line, text) if re.search(r"(?m)^127\.0\.1\.1\s", text) else text + line + "\n"
        hosts.write_text(text)
        if root == Path("/"):
            subprocess.run(["hostname", p["hostname"]], capture_output=True)
        log(f"hostname: {p['hostname']}")
    if "timezone" in p:
        zone = root / "usr/share/zoneinfo" / p["timezone"]
        if zone.is_file():
            lt = root / "etc/localtime"
            if lt.is_symlink() or lt.exists():
                lt.unlink()
            lt.symlink_to(f"/usr/share/zoneinfo/{p['timezone']}")
            (root / "etc/timezone").write_text(p["timezone"] + "\n")
            log(f"timezone: {p['timezone']}")
        else:
            log(f"timezone: '{p['timezone']}' is not a known time zone; unchanged")
    if "admin_password" in p:
        cmd = ["chpasswd"] if root == Path("/") else ["chpasswd", "-R", str(root)]
        r = subprocess.run(cmd, input=f"{ADMIN_USER}:{p['admin_password']}\n", text=True, capture_output=True)
        log("admin password: set" if r.returncode == 0 else f"admin password: failed ({r.stderr.strip()})")
    if "wifi" in p:
        write_private(nm / "sparkcade-wifi.nmconnection", wifi_keyfile(p["wifi"]))
        log(f"wifi: {p['wifi']['ssid']}")
    if "ethernet" in p:
        f = nm / "sparkcade-ethernet.nmconnection"
        if p["ethernet"]:
            write_private(f, ethernet_keyfile(p["ethernet"]))
            log(f"ethernet: static {p['ethernet']['address']}")
        elif f.exists():
            f.unlink()
            log("ethernet: back to automatic (DHCP)")
    if p["config"]:
        state = root / "var/lib/sparkcade"
        path = state / "config.json"
        try:
            cur = json.loads(path.read_text()) if path.exists() else {}
        except ValueError:
            cur = {}
        new = deep_merge(cur, p["config"])
        if "game" in p["config"]:
            g = p["config"]["game"]
            games = [x for x in cur.get("games", []) if x.get("id") != g["id"]]
            new["games"] = [g] + games
        state.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(new, indent=2))
        if root == Path("/"):
            import pwd  # Linux only; imported here so the tests also run elsewhere
            try:
                k = pwd.getpwnam(KIOSK_USER)
                os.chown(path, k.pw_uid, k.pw_gid)
            except KeyError:
                pass
        log("kiosk settings: " + ", ".join(sorted(p["config"])))


def scrub(text):
    """Blank the admin password in the file text (keeping everything else, line endings included)."""
    return re.sub(r"(?mi)^([ \t]*admin_password[ \t]*[=:])[^\r\n]*", r"\1", text)


# --------------------------------------------------------------------------- main
def mount_label(label, where, timeout=15):
    dev = Path("/dev/disk/by-label") / label
    for _ in range(timeout * 2):
        if dev.exists():
            break
        time.sleep(0.5)
    else:
        return None
    where.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["mount", "-t", "vfat", "-o", "rw,umask=077", str(dev), str(where)], capture_output=True)
    return where if r.returncode == 0 else None


def run(path, force=False, do_scrub=False, root=Path("/")):
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    stamp = root / "var/lib/sparkcade/conf-applied.sha256"
    digest = hashlib.sha256(raw).hexdigest()
    if not force and stamp.exists() and stamp.read_text().strip() == digest:
        print("sparkcade.conf unchanged since it was last applied; nothing to do")
        return 0
    default_game = None
    try:
        default_game = json.loads((HERE / "config.default.json").read_text()).get("game")
    except (OSError, ValueError):
        pass
    p = plan(read_conf(text), default_game)
    if p["errors"]:
        for e in p["errors"]:
            print(f"sparkcade.conf: {e}", file=sys.stderr)
        print("Nothing was changed. Fix sparkcade.conf and try again.", file=sys.stderr)
        return 1
    apply(p, root)
    if do_scrub and "admin_password" in p:
        cleaned = scrub(text)
        if cleaned != text:
            try:
                path.write_text(cleaned, newline="")
                raw = cleaned.encode()
                print("admin password erased from sparkcade.conf")
            except OSError as e:
                print(f"could not erase the admin password from {path}: {e}", file=sys.stderr)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(hashlib.sha256(raw).hexdigest() + "\n")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", nargs="?", type=Path)
    ap.add_argument("--from-label", help="mount the FAT partition with this label and use its sparkcade.conf")
    ap.add_argument("--force", action="store_true", help="apply even if the file has not changed")
    ap.add_argument("--scrub", action="store_true", help="erase admin_password from the file once applied")
    ap.add_argument("--root", type=Path, default=Path("/"), help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.from_label:
        mnt = mount_label(a.from_label, Path("/run/sparkcade-conf"))
        if not mnt:
            print(f"no {a.from_label} partition found; nothing to apply")
            return 0
        try:
            f = mnt / "sparkcade.conf"
            return run(f, a.force, a.scrub, a.root) if f.exists() else 0
        finally:
            subprocess.run(["umount", str(mnt)], capture_output=True)
    if not a.file:
        ap.error("give a file or --from-label")
    return run(a.file, a.force, a.scrub, a.root)


if __name__ == "__main__":
    sys.exit(main())

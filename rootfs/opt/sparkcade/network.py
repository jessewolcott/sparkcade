"""Network toolkit for the ops menu: NetworkManager (nmcli) status, Wi-Fi, IP settings
and a connectivity test. Standard library only.

The kiosk user may change network settings through a polkit rule
(/etc/polkit-1/rules.d/50-sparkcade-network.rules); the ops menu token guards the API.
Every nmcli call gets an argument list (never a shell) built from validated input.
"""
import ipaddress
import re
import shutil
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request

RUN = subprocess.run  # replaced in tests

DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
SHOWN_TYPES = ("ethernet", "wifi")


class NetError(ValueError):
    """A message for the operator (shown in the ops menu)."""


# --------------------------------------------------------------------------- nmcli
def available():
    return shutil.which("nmcli") is not None


def nmcli(*args, timeout=20):
    if not available():
        raise NetError("NetworkManager is not installed on this system")
    try:
        p = RUN(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise NetError("NetworkManager did not answer in time") from None
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip().splitlines()
        text = err[-1] if err else f"nmcli failed ({p.returncode})"
        raise NetError(re.sub(r"^Error:\s*", "", text))
    return p.stdout


def split_terse(line):
    """Split one line of `nmcli -t` output: fields separated by ':', with '\\:' and '\\\\' escaped."""
    out, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def rows(text):
    return [split_terse(line) for line in text.splitlines() if line]


def fields(text):
    """`nmcli -t -f a,b device show X` style output (one 'NAME:value' per line) -> {NAME: [values]}."""
    out = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = re.sub(r"\[\d+\]$", "", k)  # IP4.ADDRESS[1] -> IP4.ADDRESS
        v = v.replace("\\:", ":")
        if v and v != "--":
            out.setdefault(key, []).append(v)
    return out


# --------------------------------------------------------------------------- status
def status():
    if not available():
        return {"available": False, "devices": [], "saved_wifi": []}
    general = rows(nmcli("-t", "-f", "STATE,CONNECTIVITY,WIFI-HW,WIFI", "general"))
    g = general[0] if general else ["", "", "", ""]
    devices = []
    for dev, typ, state, conn in (r[:4] for r in rows(nmcli("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"))):
        if typ not in SHOWN_TYPES:
            continue
        info = fields(nmcli("-t", "-f", "GENERAL.HWADDR,GENERAL.CON-UUID,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS",
                            "device", "show", dev))
        d = {"device": dev, "type": typ, "state": state, "connection": conn if conn != "--" else "",
             "uuid": (info.get("GENERAL.CON-UUID") or [""])[0], "mac": (info.get("GENERAL.HWADDR") or [""])[0],
             "addresses": info.get("IP4.ADDRESS", []), "gateway": (info.get("IP4.GATEWAY") or [""])[0],
             "dns": info.get("IP4.DNS", []), "method": "", "static": {}}
        if d["uuid"]:
            c = fields(nmcli("-t", "-f", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns",
                             "connection", "show", d["uuid"]))
            d["method"] = (c.get("ipv4.method") or [""])[0]
            d["static"] = {"address": (c.get("ipv4.addresses") or [""])[0].split(",")[0].strip(),
                           "gateway": (c.get("ipv4.gateway") or [""])[0],
                           "dns": " ".join(x.strip() for x in ",".join(c.get("ipv4.dns", [])).split(",") if x.strip())}
        devices.append(d)
    saved = [{"name": name, "uuid": uuid}
             for name, uuid, typ in (r[:3] for r in rows(nmcli("-t", "-f", "NAME,UUID,TYPE", "connection")))
             if typ in ("802-11-wireless", "wifi")]
    return {"available": True, "state": g[0], "connectivity": g[1],
            "wifi_hw": g[2] == "enabled" if len(g) > 2 else False,
            "wifi": g[3] == "enabled" if len(g) > 3 else False,
            "devices": devices, "saved_wifi": saved}


# --------------------------------------------------------------------------- Wi-Fi
def wifi_scan(rescan=True):
    out = nmcli("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                "--rescan", "yes" if rescan else "auto", timeout=30)
    best = {}
    for r in rows(out):
        if len(r) < 4 or not r[1]:
            continue  # hidden networks have no SSID
        n = {"ssid": r[1], "signal": int(r[2] or 0), "secure": r[3] not in ("", "--"),
             "security": r[3] if r[3] != "--" else "", "in_use": r[0] == "*"}
        old = best.get(n["ssid"])
        if old is None or n["in_use"] or (n["signal"] > old["signal"] and not old["in_use"]):
            best[n["ssid"]] = n
    return sorted(best.values(), key=lambda n: (not n["in_use"], -n["signal"]))


def check_ssid(ssid):
    ssid = str(ssid or "")
    if not ssid or len(ssid.encode()) > 32:
        raise NetError("Wi-Fi network names are 1 to 32 characters")
    return ssid


def check_password(pw):
    pw = str(pw or "")
    if pw and not (8 <= len(pw) <= 63 or re.fullmatch(r"[0-9A-Fa-f]{64}", pw)):
        raise NetError("Wi-Fi passwords are 8 to 63 characters")
    return pw


def wifi_connect(ssid, password="", hidden=False):
    ssid, password = check_ssid(ssid), check_password(password)
    args = ["--wait", "45", "device", "wifi", "connect", ssid]
    if password:
        args += ["password", password]
    if hidden:
        args += ["hidden", "yes"]
    nmcli(*args, timeout=60)
    return {"ok": True}


def wifi_radio(on):
    nmcli("radio", "wifi", "on" if on else "off")
    return {"ok": True}


def forget(uuid):
    if not UUID_RE.match(str(uuid or "")):
        raise NetError("Unknown connection")
    nmcli("connection", "delete", "uuid", uuid)
    return {"ok": True}


# --------------------------------------------------------------------------- wired / IP
def check_device(dev):
    dev = str(dev or "")
    if not DEVICE_RE.match(dev):
        raise NetError("Unknown network adapter")
    return dev


def connection_for(dev):
    info = fields(nmcli("-t", "-f", "GENERAL.CON-UUID", "device", "show", dev))
    uuid = (info.get("GENERAL.CON-UUID") or [""])[0]
    if not UUID_RE.match(uuid):
        raise NetError(f"{dev} is not connected; connect it first (Reconnect, or join a Wi-Fi network)")
    return uuid


def reconnect(dev):
    """Bring the adapter's connection up again: a fresh DHCP lease, or a retry after a cable change."""
    dev = check_device(dev)
    try:
        uuid = connection_for(dev)
    except NetError:
        nmcli("--wait", "30", "device", "connect", dev, timeout=45)
        return {"ok": True}
    nmcli("--wait", "30", "connection", "up", "uuid", uuid, timeout=45)
    return {"ok": True}


def parse_ipv4_settings(method, address="", gateway="", dns=""):
    """Validate static/DHCP settings -> nmcli `connection modify` arguments."""
    if method == "auto":
        return ["ipv4.method", "auto", "ipv4.addresses", "", "ipv4.gateway", "", "ipv4.dns", ""]
    if method != "manual":
        raise NetError("Choose DHCP or static")
    try:
        iface = ipaddress.IPv4Interface(str(address).strip())
    except ValueError:
        raise NetError("Address must look like 192.168.1.50/24") from None
    if "/" not in str(address):
        raise NetError("Add the prefix length to the address, e.g. 192.168.1.50/24")
    if iface.ip in (iface.network.network_address, iface.network.broadcast_address) and iface.network.prefixlen < 31:
        raise NetError("That address is the network or broadcast address of its subnet")
    args = ["ipv4.method", "manual", "ipv4.addresses", str(iface)]
    gw = str(gateway or "").strip()
    if gw:
        try:
            gwa = ipaddress.IPv4Address(gw)
        except ValueError:
            raise NetError("Gateway must be an IPv4 address, e.g. 192.168.1.1") from None
        if gwa not in iface.network:
            raise NetError(f"Gateway {gw} is not in {iface.network}")
        args += ["ipv4.gateway", gw]
    else:
        args += ["ipv4.gateway", ""]
    servers = [s for s in re.split(r"[\s,]+", str(dns or "").strip()) if s]
    for s in servers:
        try:
            ipaddress.IPv4Address(s)
        except ValueError:
            raise NetError(f"DNS server {s} is not an IPv4 address") from None
    args += ["ipv4.dns", ",".join(servers)]
    return args


def set_ipv4(dev, method, address="", gateway="", dns=""):
    dev = check_device(dev)
    args = parse_ipv4_settings(method, address, gateway, dns)
    uuid = connection_for(dev)
    nmcli("connection", "modify", "uuid", uuid, *args)
    nmcli("--wait", "30", "connection", "up", "uuid", uuid, timeout=45)
    return {"ok": True}


# --------------------------------------------------------------------------- connectivity test
def _https(url, timeout=6):
    """(ok, detail) for an HTTPS request, explaining certificate problems."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "SparkCade"})
    try:
        code = urllib.request.urlopen(req, timeout=timeout).status
        return True, f"HTTP {code}"
    except urllib.error.HTTPError as e:
        return e.code < 500, f"HTTP {e.code}"
    except urllib.error.URLError as e:
        r = e.reason
        if isinstance(r, ssl.SSLCertVerificationError):
            msg = r.verify_message or str(r)
            if "not yet valid" in msg or "expired" in msg:
                return False, f"certificate rejected ({msg}): check the clock"
            return False, (f"certificate rejected ({msg}): a firewall may be inspecting HTTPS; "
                           "ask for an exception for this site")
        return False, str(r)
    except (OSError, ValueError) as e:
        return False, str(e)


def _ping(host):
    if not shutil.which("ping"):
        return None, "ping is not installed"
    try:
        p = RUN(["ping", "-c", "1", "-W", "2", host], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        return False, "no reply"
    m = re.search(r"time=([\d.]+) ms", p.stdout)
    return p.returncode == 0, (f"{m.group(1)} ms" if m else "no reply")


def test(game_host="play-prod.struckd.com"):
    """Step-by-step connectivity check, stopping at nothing so every result is shown."""
    results = []

    def add(name, ok, detail):
        results.append({"name": name, "ok": ok, "detail": detail})

    st = status() if available() else {"devices": []}
    up = [d for d in st["devices"] if d["addresses"]]
    add("Network adapter", bool(up),
        ", ".join(f"{d['device']} {d['addresses'][0]}" for d in up) or "no adapter has an IP address")
    gws = [d["gateway"] for d in up if d["gateway"]]
    if gws:
        ok, detail = _ping(gws[0])
        add(f"Router ({gws[0]})", ok, detail if ok is not False else "no reply (some routers ignore ping)")
    else:
        add("Router", False, "no default gateway")
    try:
        t = time.time()
        addr = socket.getaddrinfo(game_host, 443, proto=socket.IPPROTO_TCP)[0][4][0]
        add("DNS", True, f"{game_host} -> {addr} ({(time.time() - t) * 1000:.0f} ms)")
    except OSError as e:
        add("DNS", False, f"cannot look up {game_host}: {e}")
    ok, detail = _https("https://deb.debian.org/")
    add("Internet (HTTPS)", ok, detail)
    ok, detail = _https(f"https://{game_host}/")
    add("Game server", ok, detail)
    add("Clock", None, time.strftime("%Y-%m-%d %H:%M %Z"))
    return {"results": results}

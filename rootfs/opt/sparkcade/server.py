#!/usr/bin/env python3
"""SparkCade kiosk daemon.

Runs inside the kiosk's Sway session as the `kiosk` user and provides:
  * the game window's start page (play.html: waits for the network, then opens the
    Unity Spark player full screen as the top-level page)
  * the ops menu page (index.html), shown in a second Chromium window that Sway keeps
    on its own workspace until the physical operator key is held
  * the operator (ops) menu API, unlocked only by the operator key
  * RGB lighting, screen rotation, volume, cursor and power control
  * network status, Wi-Fi, IP settings and a connectivity test (network.py)
  * input activity tracking (idle/attract lighting, idle game reload)

Listens on 127.0.0.1 only. Uses only the Python standard library, plus the
optional `evdev` module for the operator key / activity tracking.
"""
import argparse
import copy
import hmac
import json
import os
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import network
import rgb

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
STATE_DIR = Path(os.environ.get("SPARKCADE_STATE", "/var/lib/sparkcade"))
CONFIG_PATH = STATE_DIR / "config.json"
DEFAULT_CONFIG_PATH = HERE / "config.default.json"

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
# The Spark player. It only lets Unity's own sites (and a few others) put it in a frame
# (CSP frame-ancestors), so the kiosk opens it as the game window's top-level page.
FRAME_URL = "https://play-prod.struckd.com/api/v1/games/game/{id}/build/latest/frame"
PAGE_URL = "https://play.unity.com/en/games/{id}/game"  # any slug resolves; none 404s
ORIENTATIONS = (0, 90, 180, 270)
OPS_TOKEN_TTL = 15 * 60  # seconds an unlocked ops session stays valid

DEV = False


# --------------------------------------------------------------------------- config
class Config:
    def __init__(self):
        self.lock = threading.RLock()
        defaults = json.loads(DEFAULT_CONFIG_PATH.read_text())
        data = {}
        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text())
            except ValueError:
                pass
        self.data = deep_merge(defaults, data)
        self.data["rgb"] = rgb.migrate(self.data["rgb"])  # old single-backend configs

    def get(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def update(self, patch):
        with self.lock:
            self.data = deep_merge(self.data, patch)
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2))
            os.replace(tmp, CONFIG_PATH)
            return copy.deepcopy(self.data)


def deep_merge(base, patch):
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def parse_game_id(text):
    """Accept a play.unity.com URL, a struckd frame URL, or a bare game UUID."""
    m = UUID_RE.search(text or "")
    return m.group(0).lower() if m else None


def fetch_title(game_id):
    try:
        req = urllib.request.Request(PAGE_URL.format(id=game_id), headers={"User-Agent": "SparkCade"})
        html = urllib.request.urlopen(req, timeout=6).read(200_000).decode("utf-8", "replace")
        m = re.search(r"<title>(.*?)</title>", html, re.S)
        if m:
            import html as htmlmod
            title = htmlmod.unescape(m.group(1)).strip()
            return re.sub(r"\s*\|\s*Unity Play\s*$", "", title).split(" by ")[0].strip() or None
    except Exception:
        pass
    return None


def game_reachable(game_id):
    try:
        req = urllib.request.Request(FRAME_URL.format(id=game_id), method="HEAD",
                                     headers={"User-Agent": "SparkCade"})
        return urllib.request.urlopen(req, timeout=6).status < 400
    except Exception:
        return False


def local_ips():
    ips = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout
        ips = out.split()
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))
            ips = [s.getsockname()[0]]
            s.close()
        except OSError:
            pass
    return ips


# --------------------------------------------------------------------------- events
class Bus:
    """Fan-out of server-sent events to connected kiosk pages."""

    def __init__(self):
        self.lock = threading.Lock()
        self.subs = []

    def subscribe(self):
        q = queue.Queue(maxsize=50)
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def publish(self, event, data=None):
        with self.lock:
            for q in list(self.subs):
                try:
                    q.put_nowait((event, data or {}))
                except queue.Full:
                    pass


# --------------------------------------------------------------------------- ops session
class Ops:
    """The ops menu can only be opened by the physical operator key.

    Pressing the key mints a token delivered over the same-origin event stream.
    If a PIN is configured, the token stays locked until the PIN is entered.
    Every mutating API call must present an unlocked token in a custom header,
    so the game (another origin, in another window) cannot change settings.
    """

    def __init__(self, cfg, bus):
        self.cfg, self.bus = cfg, bus
        self.lock = threading.Lock()
        self.token = None
        self.unlocked = False
        self.expires = 0.0
        self.is_open = False
        self.failed = 0

    def toggle(self):
        with self.lock:
            if self.is_open:
                self._close_locked()
                return
            self.token = secrets.token_urlsafe(24)
            self.unlocked = not self.cfg.get()["operator"].get("pin")
            self.expires = time.time() + OPS_TOKEN_TTL
            self.is_open = True
            self.failed = 0
            self.bus.publish("ops_open", {"token": self.token, "pin_required": not self.unlocked})
            show_ops(True)

    def close(self):
        with self.lock:
            self._close_locked()

    def _close_locked(self):
        self.token, self.unlocked, self.is_open = None, False, False
        self.bus.publish("ops_close")
        show_ops(False)

    def unlock(self, token, pin):
        with self.lock:
            if not self._token_ok(token):
                return False
            if self.failed >= 5:
                time.sleep(2)  # slow brute force; key must be re-pressed after close
            want = str(self.cfg.get()["operator"].get("pin") or "")
            if hmac.compare_digest(str(pin), want):
                self.unlocked = True
                return True
            self.failed += 1
            return False

    def _token_ok(self, token):
        return bool(self.token) and token and hmac.compare_digest(token, self.token) and time.time() < self.expires

    def authorized(self, token):
        with self.lock:
            ok = self.unlocked and self._token_ok(token)
            if ok:
                self.expires = time.time() + OPS_TOKEN_TTL
            return ok


# --------------------------------------------------------------------------- system control
def sway(*cmd):
    if not shutil.which("swaymsg") or not os.environ.get("SWAYSOCK"):
        return False
    try:
        return subprocess.run(["swaymsg", *cmd], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError) as e:
        print(f"swaymsg {' '.join(cmd)} failed: {e}")
        return False


# The two Chromium windows (see launch.sh and sway.conf). Sway moves the ops window,
# titled "SparkCade Operator", to the "ops" workspace; the game window stays on "game".
GAME_PROFILE = "chromium"  # under STATE_DIR


def show_ops(on):
    """Switch the screen to the ops menu window, or back to the game window."""
    if on:
        sway("workspace", "ops")
    else:
        sway("workspace", "game")
        sway('[workspace="game"]', "fullscreen", "enable")


def browser_pid(profile_dir, proc=Path("/proc")):
    """PID of the main Chromium process using this profile (not its helper processes)."""
    flag = f"--user-data-dir={profile_dir}".encode()
    for d in proc.glob("[0-9]*"):
        try:
            args = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if flag in args and not any(a.startswith(b"--type=") for a in args):
            return int(d.name)
    return None


def restart_game_window(bus):
    """Reload the game: the player is a top-level page we can't script, so restart the
    game window's browser, and launch.sh opens it again on the current game."""
    bus.publish("reload")  # play.html pages still waiting for the network (and --dev)
    pid = browser_pid(STATE_DIR / GAME_PROFILE)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as e:
            print(f"restarting the game window failed: {e}")


def apply_display(cfg):
    deg = cfg["display"]["orientation"]
    sway("output", "*", "transform", str(deg) if deg else "normal")
    hide = cfg["display"].get("hide_cursor", True)
    sway("seat", "*", "hide_cursor", "1" if hide else "0")


def apply_volume(cfg):
    vol = max(0, min(100, int(cfg["sound"]["volume"]))) / 100
    if shutil.which("wpctl"):
        try:
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{vol:.2f}"],
                           capture_output=True, timeout=5)
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"setting the volume failed: {e}")


def power(action):
    if DEV:
        print(f"[dev] would {action}")
        return
    cmd = {"reboot": ["systemctl", "reboot"], "shutdown": ["systemctl", "poweroff"],
           "restart_kiosk": ["sudo", "-n", "/usr/bin/systemctl", "restart", "sparkcade.service"]}[action]
    subprocess.Popen(cmd)


# --------------------------------------------------------------------------- input (operator key + activity)
class InputWatcher(threading.Thread):
    """Reads every input device via evdev: operator key presses and any activity."""

    def __init__(self, cfg, ops, activity):
        super().__init__(daemon=True)
        self.cfg, self.ops, self.activity = cfg, ops, activity
        self.devices = {}
        self.pressed_at = None
        self.fired = False

    def run(self):
        try:
            import evdev  # noqa: F401
            from select import select
        except ImportError:
            print("evdev not available: operator key disabled (use --dev to test)")
            return
        import evdev
        last_scan = 0
        while True:
            if time.time() - last_scan > 5:
                self._scan(evdev)
                last_scan = time.time()
            fds = {d.fd: d for d in self.devices.values()}
            if not fds:
                time.sleep(1)
                continue
            r, _, _ = select(list(fds), [], [], 0.2)
            for fd in r:
                dev = fds[fd]
                try:
                    for ev in dev.read():
                        self._on_event(evdev, ev)
                except OSError:
                    self.devices.pop(dev.path, None)
            self._check_hold()

    def _scan(self, evdev):
        for path in evdev.list_devices():
            if path in self.devices:
                continue
            try:
                self.devices[path] = evdev.InputDevice(path)
            except OSError:
                pass

    def _key_code(self, evdev):
        name = self.cfg.get()["operator"].get("key", "KEY_F9")
        return evdev.ecodes.ecodes.get(name)

    # Not "_handle": threading.Thread (Python 3.13+) keeps its own self._handle, which
    # would hide a method of that name and kill this thread on the first key press.
    def _on_event(self, evdev, ev):
        if ev.type in (evdev.ecodes.EV_KEY, evdev.ecodes.EV_ABS, evdev.ecodes.EV_REL):
            self.activity.touch()
        if ev.type != evdev.ecodes.EV_KEY or ev.code != self._key_code(evdev):
            return
        if ev.value == 1:  # down
            self.pressed_at, self.fired = time.time(), False
            self._check_hold()
        elif ev.value == 0:  # up
            self.pressed_at = None

    def _check_hold(self):
        if self.pressed_at is None or self.fired:
            return
        hold = self.cfg.get()["operator"].get("hold_ms", 0) / 1000
        if time.time() - self.pressed_at >= hold:
            self.fired = True
            self.ops.toggle()


class Activity(threading.Thread):
    """Switches lighting between active/idle profiles and reloads the game when idle."""

    def __init__(self, cfg, bus, lights):
        super().__init__(daemon=True)
        self.cfg, self.bus, self.lights = cfg, bus, lights
        self.last = time.time()
        self.idle = None
        self.reloaded_for_idle = False

    def touch(self):
        self.last = time.time()

    def run(self):
        while True:
            c = self.cfg.get()
            idle_for = time.time() - self.last
            idle = idle_for >= c["rgb"].get("idle_after_s", 60)
            if idle != self.idle:
                self.idle = idle
                self.lights.apply(c, idle)
            reload_min = c["game"].get("idle_reload_min", 0)
            if reload_min and idle_for >= reload_min * 60:
                if not self.reloaded_for_idle:
                    self.reloaded_for_idle = True
                    restart_game_window(self.bus)
            else:
                self.reloaded_for_idle = False
            time.sleep(1)


class Lights:
    """Thin wrapper around the light engine thread (see rgb.py)."""

    def __init__(self):
        self.engine = rgb.LightEngine()
        self.engine.start()

    def apply(self, cfg, idle=False):
        self.engine.set(cfg["rgb"], cfg["rgb"]["idle" if idle else "active"])

    def wait(self):
        return self.engine.wait_applied()

    @property
    def last_error(self):
        return self.engine.error

    @property
    def status(self):
        return self.engine.status


# --------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "SparkCade"
    app = None  # set in main

    def log_message(self, fmt, *args):
        if DEV:
            super().log_message(fmt, *args)

    # -- helpers
    def _send(self, code, body=b"", ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The Spark player needs cross-origin isolation (SharedArrayBuffer).
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "credentialless")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _authorized(self):
        return self.app.ops.authorized(self.headers.get("X-Ops-Token", ""))

    def _bad_origin(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        return origin is not None and origin not in (f"http://{host}",)

    # -- GET
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/play":
            return self._send(200, (WEB / "play.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self._send(200, self.app.public_state())
        if path == "/api/health":
            gid = self.app.cfg.get()["game"]["id"]
            return self._send(200, {"online": bool(gid) and game_reachable(gid)})
        if path == "/api/events":
            return self._events()
        if path == "/api/config":
            if not self._authorized():
                return self._send(403, {"error": "locked"})
            return self._send(200, self.app.full_state())
        if path == "/api/lights/live":
            if not self._authorized():
                return self._send(403, {"error": "locked"})
            return self._send(200, self.app.lights.engine.live())
        self._send(404, {"error": "not found"})

    def _events(self):
        if self._bad_origin():
            return self._send(403, {"error": "origin"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Embedder-Policy", "credentialless")
        self.end_headers()
        q = self.app.bus.subscribe()
        try:
            self.wfile.write(b": hello\n\n")
            self.wfile.flush()
            while True:
                try:
                    event, data = q.get(timeout=15)
                    msg = f"event: {event}\ndata: {json.dumps(data)}\n\n"
                except queue.Empty:
                    msg = ": ping\n\n"
                self.wfile.write(msg.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.app.bus.unsubscribe(q)

    # -- POST
    def do_POST(self):
        path = self.path.split("?")[0]
        if self._bad_origin() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._send(403, {"error": "forbidden"})
        try:
            body = self._json()
        except ValueError:
            return self._send(400, {"error": "bad json"})

        if path == "/api/dev/operator-key" and DEV:
            self.app.ops.toggle()
            return self._send(200, {"ok": True})
        if path == "/api/lights/event":
            # Lighting messages from a game. Nothing relays them since the player became a
            # top-level page (see README, Game events). No ops token needed:
            # the Origin check above keeps other sites out, and the rate limit keeps it cheap.
            if not self.app.event_allowed():
                return self._send(429, {"error": "slow down"})
            try:
                m = rgb.validate_event(body)
            except (ValueError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            self.app.lights.engine.game_event(m)
            if self.app.cfg.get()["rgb"].get("game_events", {}).get("enabled") and m["event"] in ("start", "score", "hit", "power", "level"):
                self.app.activity.touch()  # someone is playing
            return self._send(200, {"ok": True})
        if path == "/api/ops/unlock":
            ok = self.app.ops.unlock(self.headers.get("X-Ops-Token", ""), body.get("pin", ""))
            return self._send(200 if ok else 403, {"ok": ok})

        if not self._authorized():
            return self._send(403, {"error": "locked"})

        try:
            result = self.app.action(path, body)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        if result is None:
            return self._send(404, {"error": "not found"})
        self._send(200, result)


class App:
    def __init__(self):
        self.cfg = Config()
        self.bus = Bus()
        self.ops = Ops(self.cfg, self.bus)
        self.lights = Lights()
        self.activity = Activity(self.cfg, self.bus, self.lights)
        self._ev_lock, self._ev_tokens, self._ev_at = threading.Lock(), 40.0, time.time()

    def event_allowed(self):
        """Token bucket: 40 game light events per second, bursts of 40."""
        with self._ev_lock:
            now = time.time()
            self._ev_tokens = min(40.0, self._ev_tokens + (now - self._ev_at) * 40)
            self._ev_at = now
            if self._ev_tokens < 1:
                return False
            self._ev_tokens -= 1
            return True

    def public_state(self):
        c = self.cfg.get()
        gid = c["game"]["id"]
        return {"game": {"id": gid, "title": c["game"].get("title"),
                         "frame_url": FRAME_URL.format(id=gid) if gid else None},
                "orientation": c["display"]["orientation"]}

    def full_state(self):
        c = self.cfg.get()
        c["operator"]["pin_set"] = bool(c["operator"].pop("pin", ""))
        return {"config": c, "ips": local_ips(), "rgb_error": self.lights.last_error,
                "rgb_status": self.lights.status, "rgb_outputs": self.lights.engine.outputs_status,
                "rgb_roles": rgb.ROLES, "rgb_effects": rgb.EFFECTS, "rgb_sound_effects": rgb.SOUND_EFFECTS,
                "public": self.public_state()}

    def action(self, path, body):
        if path == "/api/ops/close":
            self.ops.close()
            return {"ok": True}

        if path == "/api/game/set":
            gid = parse_game_id(body.get("game", ""))
            if not gid:
                raise ValueError("Paste a play.unity.com game link or game ID")
            c = self.cfg.get()
            title = body.get("title") or next((g["title"] for g in c["games"] if g["id"] == gid), None) \
                or fetch_title(gid) or gid[:8]
            games = [g for g in c["games"] if g["id"] != gid]
            games.insert(0, {"id": gid, "title": title})
            self.cfg.update({"game": {"id": gid, "title": title}, "games": games[:30]})
            restart_game_window(self.bus)
            return self.full_state()

        if path == "/api/game/remove":
            c = self.cfg.get()
            games = [g for g in c["games"] if g["id"] != body.get("id")]
            self.cfg.update({"games": games})
            return self.full_state()

        if path == "/api/game/reload":
            restart_game_window(self.bus)
            return {"ok": True}

        if path == "/api/settings":
            patch = {}
            if "display" in body:
                d = body["display"]
                if "orientation" in d and int(d["orientation"]) not in ORIENTATIONS:
                    raise ValueError("bad orientation")
                patch["display"] = {k: d[k] for k in ("orientation", "hide_cursor") if k in d}
            if "sound" in body:
                patch["sound"] = {"volume": max(0, min(100, int(body["sound"]["volume"])))}
            if "game" in body:
                patch["game"] = {"idle_reload_min": max(0, int(body["game"].get("idle_reload_min", 0)))}
            if "rgb" in body:
                patch["rgb"] = rgb.validate(body["rgb"])
            if "operator" in body:
                o = body["operator"]
                op = {}
                if "key" in o:
                    if not re.fullmatch(r"(KEY|BTN)_[A-Z0-9_]+", o["key"]):
                        raise ValueError("Key must look like KEY_F9 or BTN_START")
                    op["key"] = o["key"]
                if "hold_ms" in o:
                    op["hold_ms"] = max(0, min(10000, int(o["hold_ms"])))
                if "pin" in o:
                    if o["pin"] and not re.fullmatch(r"\d{4,8}", str(o["pin"])):
                        raise ValueError("PIN must be 4-8 digits (or empty to remove)")
                    op["pin"] = str(o["pin"])
                patch["operator"] = op
            c = self.cfg.update(patch)
            if "display" in patch:
                apply_display(c)
                self.bus.publish("orientation", {"orientation": c["display"]["orientation"]})
            if "sound" in patch:
                apply_volume(c)
            if "rgb" in patch:
                self.lights.apply(c, idle=False)
                self.lights.wait()
            return self.full_state()

        if path == "/api/lights/discover":
            try:
                return {"openrgb": rgb.discover_openrgb(), "error": None}
            except OSError:
                return {"openrgb": [], "error": "OpenRGB service not reachable (check: systemctl status sparkcade-openrgb)"}
            except Exception as e:
                return {"openrgb": [], "error": f"OpenRGB error: {e}"}

        if path == "/api/rgb/test":
            c = self.cfg.get()
            self.lights.apply(c, idle=bool(body.get("idle")))
            err = self.lights.wait()
            return {"ok": err is None, "error": err, "status": self.lights.status}

        if path == "/api/system/power":
            action = body.get("action")
            if action not in ("reboot", "shutdown", "restart_kiosk"):
                raise ValueError("bad action")
            power(action)
            return {"ok": True}

        # Network toolkit (network.py raises NetError, a ValueError, with a message for the operator).
        if path == "/api/net/status":
            return network.status()
        if path == "/api/net/scan":
            return {"networks": network.wifi_scan(bool(body.get("rescan", True)))}
        if path == "/api/net/wifi/connect":
            return network.wifi_connect(body.get("ssid"), body.get("password", ""), bool(body.get("hidden")))
        if path == "/api/net/wifi/radio":
            return network.wifi_radio(bool(body.get("on")))
        if path == "/api/net/forget":
            return network.forget(body.get("uuid"))
        if path == "/api/net/reconnect":
            return network.reconnect(body.get("device"))
        if path == "/api/net/ipv4":
            return network.set_ipv4(body.get("device"), body.get("method"), body.get("address", ""),
                                    body.get("gateway", ""), body.get("dns", ""))
        if path == "/api/net/test":
            return network.test()
        return None


def main():
    global DEV, STATE_DIR, CONFIG_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--dev", action="store_true", help="enable POST /api/dev/operator-key for testing")
    ap.add_argument("--state", help="state directory (default /var/lib/sparkcade)")
    args = ap.parse_args()
    DEV = args.dev
    if args.state:
        STATE_DIR = Path(args.state)
        CONFIG_PATH = STATE_DIR / "config.json"

    app = App()
    Handler.app = app
    # Listen first, so the kiosk page loads even if a setup step below is slow or fails.
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    srv.daemon_threads = True
    print(f"SparkCade listening on http://127.0.0.1:{args.port}", flush=True)

    c = app.cfg.get()
    for step in (apply_display, apply_volume):
        try:
            step(c)
        except Exception as e:  # noqa: BLE001  never let display/audio setup stop the kiosk
            print(f"{step.__name__} failed: {e!r}", flush=True)
    app.activity.start()
    InputWatcher(app.cfg, app.ops, app.activity).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()

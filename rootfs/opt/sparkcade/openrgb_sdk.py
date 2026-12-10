"""Minimal OpenRGB SDK client (standard library only).

Talks to the OpenRGB server started by sparkcade-openrgb.service over its
TCP SDK protocol, so colour changes are near-instant (no re-detecting hardware
per change, unlike the `openrgb` command line).

Packet header (little endian): b"ORGB", device index u32, packet id u32, data size u32.
We negotiate protocol version 3 at most, whose controller description layout is
stable across OpenRGB 0.8 to 1.x.
"""
import select
import socket
import struct

MAGIC = b"ORGB"
HEADER = struct.Struct("<4sIII")

REQUEST_CONTROLLER_COUNT = 0
REQUEST_CONTROLLER_DATA = 1
REQUEST_PROTOCOL_VERSION = 40
SET_CLIENT_NAME = 50
DEVICE_LIST_UPDATED = 100
UPDATELEDS = 1050
SETCUSTOMMODE = 1100

CLIENT_PROTOCOL = 3


class Device:
    def __init__(self, index, name, num_leds):
        self.index, self.name, self.num_leds = index, name, num_leds

    def __repr__(self):
        return f"{self.name} ({self.num_leds} LEDs)"


class _Reader:
    def __init__(self, data):
        self.d, self.o = data, 0

    def take(self, n):
        if self.o + n > len(self.d):
            raise ValueError("controller data truncated")
        b = self.d[self.o:self.o + n]
        self.o += n
        return b

    def u16(self):
        return struct.unpack("<H", self.take(2))[0]

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def string(self):
        return self.take(self.u16()).rstrip(b"\0").decode("utf-8", "replace")


def parse_controller(data, proto):
    """Parse a controller description (protocol 0-3). Returns (name, num_leds)."""
    r = _Reader(data)
    r.u32()  # data size
    r.i32()  # device type
    name = r.string()
    if proto >= 1:
        r.string()  # vendor
    for _ in range(4):  # description, version, serial, location
        r.string()
    num_modes = r.u16()
    r.i32()  # active mode
    for _ in range(num_modes):
        r.string()          # mode name
        r.take(4 + 4 + 8)   # value, flags, speed min/max
        if proto >= 3:
            r.take(8)       # brightness min/max
        r.take(8 + 4)       # colors min/max, speed
        if proto >= 3:
            r.take(4)       # brightness
        r.take(4 + 4)       # direction, color mode
        r.take(4 * r.u16())  # mode colours
    for _ in range(r.u16()):  # zones
        r.string()
        r.take(4 + 12)      # type, leds min/max/count
        r.take(r.u16())     # matrix map (height, width, map) when present
    num_leds = r.u16()
    return name, num_leds


class OpenRGBClient:
    def __init__(self, host="127.0.0.1", port=6742, name="SparkCade", timeout=3.0):
        self.host, self.port, self.name, self.timeout = host, port, name, timeout
        self.sock = None
        self.proto = 0
        self.devices = []
        self.needs_refresh = False
        self.take_control = True

    # ------------------------------------------------------------ connection
    @property
    def connected(self):
        return self.sock is not None

    def connect(self, take_control=True):
        self.take_control = take_control
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Protocol 0 servers never answer this request, so wait briefly.
        self._send(REQUEST_PROTOCOL_VERSION, struct.pack("<I", CLIENT_PROTOCOL))
        try:
            server = struct.unpack("<I", self._recv(REQUEST_PROTOCOL_VERSION, timeout=1.0))[0]
            self.proto = min(CLIENT_PROTOCOL, server)
        except socket.timeout:
            self.proto = 0
        self._send(SET_CLIENT_NAME, self.name.encode() + b"\0")
        self.refresh()

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.devices = []

    def refresh(self):
        """Re-read the device list and put every device in direct (custom) mode."""
        self._send(REQUEST_CONTROLLER_COUNT)
        count = struct.unpack("<I", self._recv(REQUEST_CONTROLLER_COUNT))[0]
        devices = []
        for i in range(count):
            self._send(REQUEST_CONTROLLER_DATA, struct.pack("<I", self.proto), dev=i)
            name, leds = parse_controller(self._recv(REQUEST_CONTROLLER_DATA), self.proto)
            if leds:
                if self.take_control:
                    self._send(SETCUSTOMMODE, dev=i)
                devices.append(Device(i, name, leds))
        self.devices = devices
        self.needs_refresh = False

    # ------------------------------------------------------------ output
    def update_leds(self, device, colors):
        """colors: list of (r, g, b), one per LED of the device."""
        n = len(colors)
        payload = struct.pack("<IH", 4 + 2 + 4 * n, n) + b"".join(
            struct.pack("<BBBx", r, g, b) for r, g, b in colors)
        self._send(UPDATELEDS, payload, dev=device.index)

    def poll(self):
        """Handle unsolicited notifications (hotplug) without blocking."""
        while self.sock and select.select([self.sock], [], [], 0)[0]:
            pkt_id, _ = self._read_packet()
            if pkt_id == DEVICE_LIST_UPDATED:
                self.needs_refresh = True
        if self.needs_refresh:
            self.refresh()

    # ------------------------------------------------------------ wire
    def _send(self, pkt_id, data=b"", dev=0):
        if not self.sock:
            raise ConnectionError("not connected to OpenRGB")
        self.sock.sendall(HEADER.pack(MAGIC, dev, pkt_id, len(data)) + data)

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("OpenRGB closed the connection")
            buf += chunk
        return buf

    def _read_packet(self):
        magic, _dev, pkt_id, size = HEADER.unpack(self._recv_exact(HEADER.size))
        if magic != MAGIC:
            raise ConnectionError("bad packet from OpenRGB")
        return pkt_id, self._recv_exact(size)

    def _recv(self, want_id, timeout=None):
        old = self.sock.gettimeout()
        if timeout is not None:
            self.sock.settimeout(timeout)
        try:
            while True:
                pkt_id, data = self._read_packet()
                if pkt_id == want_id:
                    return data
                if pkt_id == DEVICE_LIST_UPDATED:
                    self.needs_refresh = True
        finally:
            self.sock.settimeout(old)

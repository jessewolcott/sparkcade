# SparkCade OS

A locked-down Linux arcade appliance for **Unity Spark / Unity Play** games.
It boots straight into one game, full screen. It has RGB lighting, landscape or portrait
cabinet support, and an operator menu behind a physical key.

```
power on → quiet boot → Sway (no key bindings) → Chromium kiosk → local wrapper page → game iframe
                                                                         ▲
                     operator key (USB encoder / keyboard) → sparkcade daemon ─┘ ops menu overlay
```

Default game: [LỘN XỘN (lonxon)](https://play.unity.com/en/games/0848f937-4cfe-4137-a614-cbac2d6331be/lon-xon-lonxon).
You can switch games from the ops menu.

---

## Features

- **Full screen and locked down.** Only the chosen game is reachable. There's no way out to a desktop, a console or other websites.
- **Operator key.** Hold a physical key or button to open the ops menu. You can add a PIN.
- **Orientation.** Landscape, portrait, or either one flipped 180°. Touch input rotates with the screen.
- **RGB lighting.** Separate *playing* and *idle/attract* light profiles. Works with [WLED](https://kno.wled.ge/) LED strips or [OpenRGB](https://openrgb.org/) PC hardware.
- **Game switching.** Paste any `play.unity.com` game link. The kiosk keeps a list of saved games.
- **Arcade niceties.** Volume control, reload after idle time, a "waiting for network" screen, and reboot/shutdown buttons.
- **Touch friendly.** The ops menu has an on-screen keyboard and PIN pad, so no keyboard is needed in the cabinet.

## Recommended hardware (x86 mini PC)

| Part | Notes |
|---|---|
| Mini PC | Any x86-64 machine with Intel UHD/Iris Xe (N100 class or better) or AMD Radeon integrated graphics. 8 GB RAM, 64 GB+ storage. |
| Display | Any HDMI/DisplayPort monitor. USB touchscreens work without setup. |
| Operator key | A keyswitch wired to a USB arcade encoder ("zero delay" board) or a USB keyboard encoder. |
| Lights (optional) | An ESP32 running WLED and a WS2812/SK6812 LED strip, on the same network. Or a USB RGB controller that OpenRGB supports. |
| Network | Ethernet is recommended. Wi-Fi works, but it has to be set up before locking down (see below). |

## Install on a mini PC

### 1. Firmware (BIOS/UEFI) settings
- **Power on after AC loss** (sometimes called "restore on AC power"): **On**, so the cabinet boots when it's switched on at the wall.
- **USB and network boot:** **Off**, once installation is done.
- **Firmware/setup password:** set one. Software can't stop someone from booting a USB stick otherwise.

### 2. Option A: install on Debian (recommended)
1. Install **Debian 13 (trixie)** from the [netinst image](https://www.debian.org/distrib/netinst).
   On the software selection screen, untick every desktop and leave only *standard system utilities*.
2. *(Wi-Fi only)* Connect to Wi-Fi now, for example with `nmtui` after the installer below adds NetworkManager, or during the Debian install.
3. Copy this repository to the machine, then run:
   ```bash
   sudo ./install.sh
   ```
   The installer adds graphics, video and Wi-Fi drivers, sets everything up, and reboots into the game.

### 2. Option B: flash a pre-built disk image
Build it on any Linux machine with mkosi v24+:
```bash
sudo apt install mkosi systemd-repart systemd-boot
```
```bash
cd image && ./build-image.sh
```
Then write `sparkcade.raw` to the mini PC's drive (or to a USB stick and `dd` it from a live system):
```bash
sudo dd if=sparkcade.raw of=/dev/sdX bs=4M status=progress conv=fsync
```

### Raspberry Pi 4/5 (also supported)
Flash **Raspberry Pi OS Lite (64-bit)**, then run the installer:
```bash
sudo ./install.sh --gpio-key 17
```
This turns a keyswitch wired between GPIO17 and GND into the operator key.

## Using it

### Operator key
- By default, **hold F12 for 1 second** to open the ops menu. Press it again (or tap *Close & resume*) to go back to the game.
- To use an arcade button, open **Ops → Operator** and enter its Linux input name. Examples: `BTN_TRIGGER_HAPPY1`, `BTN_START`, `KEY_SCROLLLOCK`.
  To find a button's name, plug in a keyboard, open a console before installing, and run `sudo evtest`.
- You can set a 4–8 digit PIN. The menu then asks for it on an on-screen keypad.

### Ops menu
| Tab | What's there |
|---|---|
| Game | Add a game by link or ID, switch between saved games, reload, and auto-reload after N idle minutes |
| Display | Landscape / portrait / flipped, cursor auto-hide |
| Lights | Controller (none / WLED / OpenRGB), *playing* and *idle* profiles (effect, colour, brightness, speed), idle timeout, preview |
| Sound | Master volume |
| Operator | Key name, hold time, PIN |
| System | IP address, restart kiosk, reboot, shut down (each needs two taps) |

Settings are saved in `/var/lib/sparkcade/config.json`.

## How it works

The Unity Play page shows each game inside a frame served from Unity's player host. SparkCade loads that player directly:

```
https://play-prod.struckd.com/api/v1/games/game/<game-id>/build/latest/frame
```

This always serves the latest published build, without the site header or cookie/consent dialogs. The Spark player needs
cross-origin isolation, so the local wrapper page sends `COOP: same-origin` and
`COEP: credentialless` headers and embeds the player with `allow="cross-origin-isolated"`.

### Lockdown
- Sway runs with **no key bindings**, so there's no exit, launcher or window switching. Every window is forced full screen.
- Ctrl+Alt+F-keys are remapped (`srvrkeys:none`), so they can't switch to a text console. All gettys are masked and `NAutoVTs=0`.
- SysRq is off. The `kiosk` user has no password and no login shell.
- Chromium managed policy: a URL allowlist (local page and game host only). DevTools, downloads, file dialogs, printing, `chrome://` pages and extensions are all blocked.
- Chromium respawns if it's closed, and the whole session respawns if it's killed.
- GRUB is hidden and its recovery entries are removed. The daemon only listens on `127.0.0.1`.

### Ops menu security
Only the physical key can open the menu. A key press creates a one-time token, delivered to the wrapper page over a
same-origin event stream. If a PIN is set, the token only works after the PIN is entered. Every settings request
must carry the token in a custom header with a JSON body, and requests from other origins are rejected.
So the game, or anything else in the browser, can't change settings.

## Repository layout

```
install.sh                          Installer for Debian 13 / Raspberry Pi OS
image/                              mkosi config for a bootable x86-64 UEFI disk image
rootfs/                             Files copied onto the target system
  opt/sparkcade/server.py           Daemon: wrapper page, ops API, operator key, lights, rotation, volume, power
  opt/sparkcade/rgb.py              WLED and OpenRGB backends
  opt/sparkcade/web/index.html      Game wrapper and ops menu UI
  opt/sparkcade/launch.sh           Starts the daemon and keeps Chromium running
  opt/sparkcade/sway.conf           Compositor config with no key bindings
  opt/sparkcade/config.default.json Default settings
  etc/chromium/policies/managed/    Chromium lockdown policy
  etc/systemd/…                     Kiosk service and logind settings
```

## Development

The daemon only needs Python 3 (the `evdev` module is optional). Run it on any machine:

```bash
cd rootfs/opt/sparkcade && python3 server.py --dev --state /tmp/sparkcade-state
```

Open <http://127.0.0.1:8080/> in Chrome. To simulate the operator key:

```bash
curl -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/api/dev/operator-key
```

## Status

- **Tested** on macOS against the live Unity servers:
  - the game runs inside the wrapper, cross-origin isolated;
  - the ops menu UI;
  - token, PIN and cross-origin lockout;
  - switching games by link, and title lookup;
  - WLED output;
  - operator-key hold logic.
- **Not yet tested on real hardware:**
  - `install.sh` and the Sway/Chromium session;
  - rotation;
  - OpenRGB;
  - the Raspberry Pi GPIO key;
  - the mkosi image build.

## Known limitations

- There's no Wi-Fi setup screen in the ops menu yet. Use Ethernet, or set Wi-Fi up before installing.
- Games depend on Unity's player host (`play-prod.struckd.com`). If Unity changes it, update `FRAME_URL` in
  `server.py` and the Chromium policy.
- Unity Play's terms apply to the games you run.

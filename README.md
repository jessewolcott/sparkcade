<p align="center">
  <img src="docs/banner.svg" alt="SparkCade OS: Linux arcade kiosk for Unity Spark games" width="100%">
</p>

<p align="center">
  <img alt="Debian 13" src="https://img.shields.io/badge/Debian-13_trixie-A81D33?style=for-the-badge&logo=debian&logoColor=white">
  <img alt="x86-64 and Raspberry Pi" src="https://img.shields.io/badge/runs_on-x86--64_%7C_Raspberry_Pi-00e5ff?style=for-the-badge">
  <img alt="Sway and Chromium" src="https://img.shields.io/badge/Sway_%2B_Chromium-kiosk-ff2bd6?style=for-the-badge">
  <img alt="Python standard library" src="https://img.shields.io/badge/python-stdlib_only-3ddc84?style=for-the-badge&logo=python&logoColor=white">
</p>

<p align="center">
  <b>A locked-down Linux arcade appliance for Unity Spark / Unity Play games.</b><br>
  It boots straight into one game, full screen. It has RGB lighting, portrait or landscape cabinet support,
  and an operator menu behind a physical key.
</p>

<p align="center">
  Default game: <a href="https://play.unity.com/en/games/0848f937-4cfe-4137-a614-cbac2d6331be/lon-xon-lonxon">LỘN XỘN (lonxon)</a>. You can switch games from the ops menu.
</p>

<p align="center">
  <img src="docs/features.svg" alt="Operator key, RGB lighting, portrait or landscape, locked down" width="100%">
</p>

## The operator menu

Hold the operator key and the menu slides over the running game. It's built for touchscreens: big buttons, an on-screen keyboard, and a PIN pad.

<table>
  <tr>
    <td width="50%"><img src="docs/ops-game.jpg" alt="Ops menu: game tab with saved games"></td>
    <td width="50%"><img src="docs/ops-lights.jpg" alt="Ops menu: cabinet layout with four light outputs and a live rainbow preview flowing across them"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Game:</b> paste a Unity Play link, then switch between saved games</sub></td>
    <td align="center"><sub><b>Lights:</b> cabinet layout with a live preview</sub></td>
  </tr>
</table>

---

## Features

- **Full screen and locked down.** Only the chosen game is reachable. There's no way out to a desktop, a console or other websites.
- **Operator key.** Hold a physical key or button to open the ops menu. You can add a PIN.
- **Orientation.** Landscape, portrait, or either one flipped 180°. Touch input rotates with the screen.
- **RGB lighting.** Separate *playing* and *idle/attract* light profiles. Mix any number of [WLED](https://kno.wled.ge/) LED strips and [OpenRGB](https://openrgb.org/) PC devices in one cabinet layout, and effects flow across all of them as one track.
- **Game-reactive lights.** Games can send events (score, miss, combo, win) that flash and colour the cabinet. [See it in action](#game-events).
- **Sound-reactive lights.** The *music* effect listens to the game's own audio and pulses the lights to its loudness and beat. No changes to the game needed.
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
| Lights | Cabinet layout: add WLED controllers and OpenRGB devices, order them, set position, reverse, on/off and per-output effect, with a live preview of every output. Sound level and beat meter, *playing* and *idle* profiles (effect, colour, brightness, speed or beat sensitivity), idle timeout, preview |
| Sound | Master volume |
| Operator | Key name, hold time, PIN |
| System | IP address, restart kiosk, reboot, shut down (each needs two taps) |

Settings are saved in `/var/lib/sparkcade/config.json`.

## Lighting

### Effects
| Effect | What it does |
|---|---|
| **music (sound-reactive)** | Listens to what the kiosk is playing. Loudness drives a VU meter that grows from the middle of the strip, every bass beat flashes white, and the colour steps around the colour wheel on each beat. The *speed* slider sets beat sensitivity. Default for *playing*. |
| static colour, breathe, colour loop, rainbow wave, blink, off | Classic effects. *Rainbow wave* is the default for *idle/attract*. |

**How the music effect works:** the daemon captures the default audio output's monitor with `parec` (PipeWire's PulseAudio
layer), at 11 kHz mono. It tracks loudness with automatic gain, so quiet and loud games both fill the meter. It detects
beats when bass energy (below 150 Hz) jumps well above its one-second average. Audio capture only runs while a
profile in use has the music effect. It costs about 2% of one CPU core.

### Cabinet layout
The Lights tab holds a list of **light outputs**. Each one is a WLED controller or an OpenRGB device. You can mix as many
as you like (up to 16 outputs).

- **One track.** Outputs are joined in list order into one long strip. Every frame is drawn once across the whole track and
  then split between outputs, so a rainbow runs around the cabinet and the music meter spreads over every device. Beats
  hit all of them in the same frame.
- **Per output:** a position label (marquee, left side, right side, top, control panel, underglow, speakers, other),
  **reverse** for a strip mounted backwards, **on/off**, and an optional **own effect** (for example a steady white
  marquee while the rest follows the show). An own effect uses that profile's brightness.
- **Live preview.** A bar at the top shows each output sized by its LED count and coloured with what it is showing right now.
  Each output also shows its LED count or its error ("WLED not reachable", "device not found in OpenRGB").
- **"All other OpenRGB devices"** lights every OpenRGB device you haven't added by name, so new hardware just works.
  Two devices with the same name are listed as `Name` and `Name #2`.
- Old configs with a single controller are converted to a one-output layout on first start.

### Game events
<p align="center">
  <img src="docs/lights.gif" width="600" alt="Animated cabinet: idle rainbow, then the lights fade to the song's pink, pulse on scores, flash red on misses, sweep a rainbow on a 100 combo, chase when the song is cleared, and fade to cyan at game over">
  <br><sub>SparkCade's light engine reacting to a scripted LỘN XỘN session (simulated game and audio, real engine output). Render it again with <code>docs/render-lights-gif.py</code>.</sub>
</p>

A game can drive the lights directly by posting small messages to the kiosk page. LỘN XỘN does this when
**CABINET LIGHTS** is turned on in its own operator menu (F10).

```js
window.top.postMessage({ source: "sparkcade", v: 1, event: "hit", value: 0, color: "#ff2bd6" }, "*");
```

| Event | Meaning | Default reaction |
|---|---|---|
| `start` | a round or song begins | none (its `color` becomes the show colour) |
| `score` | points earned (`value` = points) | pulse, bigger for more points, capped so 20/s doesn't strobe |
| `hit` | damage or a miss | red flash |
| `power` | power-up or big combo | rainbow sweep along the track |
| `level` | level or song cleared | chase in the show colour |
| `over` | game over, back to attract | slow fade to dim cyan |
| `color` | mood change | sets the show colour |

- The ops menu's **Game events** card turns this on or off, sets whether the game's colours replace the profile
  colour (they fade over half a second), and picks the reaction and colour for each event. Each row has a **Test** button,
  and the card shows the last event received, which is handy for checking a game's integration.
- Reactions are drawn on top of whatever effect is running, across the whole track. Outputs with their own effect are left alone.
- **Security:** messages arrive from a `data:` page inside the game, so their origin is `"null"`. The kiosk page
  accepts a message only if it comes from a window inside the game frame, then forwards it to the daemon. The daemon
  checks every field and allows 40 events a second. Game events also count as player activity, so the lights switch to the
  *playing* profile when a song starts.
- No extra bridge is needed: the daemon that already drives WLED and OpenRGB runs the effects.

### Controllers
- **WLED:** SparkCade streams every effect over WLED's realtime UDP protocol (DNRGB, port 21324): 30 fps for animated
  effects, twice a second for static ones. It asks `/json/info` for the LED count. WLED goes back to its own effect two
  seconds after streaming stops (for example when the kiosk shuts down). Strips over 489 LEDs are sent in several packets.
- **OpenRGB:** `sparkcade-openrgb.service` runs OpenRGB headless as an SDK server on `127.0.0.1:6742`, as root so it can reach
  SMBus, HID and USB-serial devices. SparkCade puts each device in direct mode and streams effects to it,
  so effects look the same on every device. Hotplugged devices are picked up automatically. The ops menu lists devices
  without taking them over, and SparkCade lets go of OpenRGB entirely when no output uses it.
  - Check the service: `systemctl status sparkcade-openrgb`
  - Its OpenRGB settings live in `/var/lib/sparkcade-openrgb/`. A DIY Arduino/ESP USB-serial strip (Adalight/TPM2) has to be
    added to OpenRGB's settings there by hand for now: set it up in the OpenRGB app on another computer, then copy over `OpenRGB.json`.

## How it works

<p align="center">
  <img src="docs/architecture.svg" alt="Boot chain: power on, systemd, Sway, Chromium kiosk, wrapper page with the game iframe. The sparkcade daemon reads the operator key and drives lights, rotation, volume and power." width="100%">
</p>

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
tests/                              Lighting tests (fake OpenRGB and WLED, synthesized music)
docs/                               README graphics, screenshots, render-lights-gif.py (makes lights.gif)
image/                              mkosi config for a bootable x86-64 UEFI disk image
rootfs/                             Files copied onto the target system
  opt/sparkcade/server.py           Daemon: wrapper page, ops API, operator key, lights, rotation, volume, power
  opt/sparkcade/rgb.py              Light engine: effects, music mode, WLED and OpenRGB output
  opt/sparkcade/audio.py            Audio capture, loudness and beat detection
  opt/sparkcade/openrgb_sdk.py      OpenRGB SDK client (standard library only)
  opt/sparkcade/openrgb-server.sh   Starts OpenRGB headless for sparkcade-openrgb.service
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

Run the lighting tests (no hardware needed):

```bash
python3 -m unittest discover -s tests -v
```

To feed the music effect from something other than `parec`, set `SPARKCADE_AUDIO_CMD` to a command that writes
11025 Hz mono 16-bit little-endian PCM to stdout.

## Status

- **Tested** on macOS against the live Unity servers:
  - the game runs inside the wrapper, cross-origin isolated;
  - the ops menu UI;
  - token, PIN and cross-origin lockout;
  - switching games by link, and title lookup;
  - the cabinet layout editor, end to end with a fake WLED controller and three fake OpenRGB devices;
  - operator-key hold logic.
- **Tested with fakes** (`tests/`): the OpenRGB SDK client, checked against OpenRGB's own serialization code
  (protocols 0–3, hotplug); beat detection on synthesized music; the light engine end to end at about 30 fps;
  layouts (one continuous track across outputs, reverse, per-output effects, mixed WLED and OpenRGB, config migration).
- **Game events tested with a stand-in game:** a fake game page, nested like LỘN XỘN's bridge, sent `start`, `hit` and `color`
  through the kiosk page to a fake OpenRGB device. A message from outside the game frame was ignored. Not yet tested with the
  real LỘN XỘN build.
- **Not yet tested on real hardware:**
  - `install.sh` and the Sway/Chromium session;
  - rotation;
  - real WLED and OpenRGB hardware and the `sparkcade-openrgb` service;
  - audio capture with `parec` on PipeWire, and how beat detection feels with real game music;
  - the Raspberry Pi GPIO key;
  - the mkosi image build.

## Known limitations

- There's no Wi-Fi setup screen in the ops menu yet. Use Ethernet, or set Wi-Fi up before installing.
- Games depend on Unity's player host (`play-prod.struckd.com`). If Unity changes it, update `FRAME_URL` in
  `server.py` and the Chromium policy.
- Unity Play's terms apply to the games you run.

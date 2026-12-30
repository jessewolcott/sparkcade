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
- **Sound-reactive lights.** Eight effects follow the bass, mids, treble and beat of whatever the game plays. They work with any game, with no changes to it. [See them in action](#lighting).
- **Patterns, flashing and spotlights.** Comet, theatre chase, twinkle, fire, strobe, a sweeping beam and more. RGB spotlights get their own mode.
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
| Network | Ethernet is recommended. Wi-Fi works too: join a network from **Ops → Network**. |

## Install on a mini PC

### 1. Firmware (BIOS/UEFI) settings
- **Power on after AC loss** (sometimes called "restore on AC power"): **On**, so the cabinet boots when it's switched on at the wall.
- **USB and network boot:** **Off**, once installation is done.
- **Firmware/setup password:** set one. Software can't stop someone from booting a USB stick otherwise.

### 2. Option A: auto-install USB stick (easiest)
A USB stick that sets up a mini PC with no questions asked. It's the Debian 13 netinst image with this repository
and a preseed file added, plus every package SparkCade needs, so **installing needs no network**. You need a USB
stick of 4 GB or more. (The game itself streams from Unity, so the cabinet needs internet to play.)

> [!WARNING]
> Booting the stick **erases the mini PC's internal disk** after a 10-second countdown. The stick isn't touched.
> Don't leave it plugged into a PC you want to keep.

**Get the image (Windows).** Every push to `main` that changes `install.sh`, `rootfs/` or `installer/` builds
`sparkcade-installer.iso` with GitHub Actions ([Installer ISO](.github/workflows/installer-iso.yml)). Download the newest build with the
[GitHub CLI](https://cli.github.com/) (`winget install GitHub.cli`, then `gh auth login`):
```powershell
.\installer\Get-InstallerIso.ps1          # newest successful build -> out\sparkcade-installer.iso
.\installer\Get-InstallerIso.ps1 -Build   # start a new build of main first, wait, then download
.\installer\Get-InstallerIso.ps1 -Local   # build on this PC with WSL instead
```
On Linux, or in WSL, build it yourself: `sudo apt install xorriso curl openssl` plus Docker (used to download the
packages for the stick), then `installer/build-iso.sh`. Without Docker, `installer/build-iso.sh --online` makes the
older, smaller image that downloads everything during the install and needs Ethernet on the mini PC.

**Write the stick.** Use [Rufus](https://rufus.ie/) and pick **DD Image** mode when it asks (ISO mode breaks the boot
menu), or [balenaEtcher](https://etcher.balena.io/). Both need admin rights. Everything on the stick is erased.

**Install.**
1. Plug the stick into the mini PC and boot from USB (often F7, F11 or F12 at power-on). No network cable needed.
2. Wait. The installer picks the largest internal disk, installs Debian, then runs `install.sh`. Nothing asks
   for input. It takes about 10–20 minutes.
3. When the PC **switches itself off**, pull out the stick and power it on. It boots into the game.

The install log is at `/var/log/sparkcade-install.log` on the new system. If `install.sh` fails there, the installer
stops with *"Execution of preseeded command late.sh failed"*; the setup files stay in `/opt/sparkcade-installer`
(bundled packages included) so you can sign in as `sparkadmin` and rerun `sudo bash /opt/sparkcade-installer/install.sh`.
That needs an admin password set at build time (below). The installed system is on Debian 13's release packages;
run `sudo apt update && sudo apt full-upgrade` once it's online to get security updates.

**Build options** (environment variables for `build-iso.sh`, or repository settings for the CI build):

| Setting | Default | CI |
|---|---|---|
| `ADMIN_PASSWORD`: password for the `sparkadmin` user (in the `sudo` group) | none: the account is locked, as root is | secret `SPARKCADE_ADMIN_PASSWORD` |
| `TIMEZONE` | `America/New_York` | variable `SPARKCADE_TIMEZONE` |
| `--no-openrgb` (flag) | OpenRGB installed | edit the workflow |
| `--online` (flag): don't bundle packages; the install downloads them and needs Ethernet | packages bundled | edit the workflow |

The repository is public, so anyone signed in to GitHub can download the CI image. If you set an admin password,
use a strong one: its hash is inside the image.

### 2. Option B: install on Debian by hand
1. Install **Debian 13 (trixie)** from the [netinst image](https://www.debian.org/distrib/netinst).
   On the software selection screen, untick every desktop and leave only *standard system utilities*.
2. *(Wi-Fi only)* Connect to Wi-Fi now, for example with `nmtui` after the installer below adds NetworkManager, or during the Debian install.
3. Copy this repository to the machine, then run:
   ```bash
   sudo ./install.sh
   ```
   The installer adds graphics, video and Wi-Fi drivers, sets everything up, and reboots into the game.

### 2. Option C: flash a pre-built disk image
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
- By default, **hold F9 for 1 second** to open the ops menu (F9 is a key Chromium does not use). Press it again (or tap *Close & resume*) to go back to the game.
- To use an arcade button, open **Ops → Operator** and enter its Linux input name. Examples: `BTN_TRIGGER_HAPPY1`, `BTN_START`, `KEY_SCROLLLOCK`.
  To find a button's name, plug in a keyboard, open a console before installing, and run `sudo evtest`.
- You can set a 4–8 digit PIN. The menu then asks for it on an on-screen keypad.

### Ops menu
| Tab | What's there |
|---|---|
| Game | Add a game by link or ID, switch between saved games, reload, and auto-reload after N idle minutes |
| Display | Landscape / portrait / flipped, cursor auto-hide |
| Lights | Cabinet layout: add WLED controllers and OpenRGB devices, order them, set position, reverse, on/off and per-output effect, with a live preview of every output. Meters for loudness, bass, mids, treble and beat, *playing* and *idle* profiles (effect, colour, brightness, speed or beat sensitivity), idle timeout, preview |
| Sound | Master volume |
| Network | Status of each adapter (IP, gateway, DNS, MAC) with Reconnect, Wi-Fi scan / join / forget, DHCP or static IP, and a network test (adapter, router, DNS, internet, game server, clock) that also spots firewalls inspecting HTTPS |
| Operator | Key name, hold time, PIN |
| System | IP address, restart kiosk, reboot, shut down (each needs two taps) |

Settings are saved in `/var/lib/sparkcade/config.json`.

## Lighting

<p align="center">
  <img src="docs/lights.gif" width="600" alt="Animated cabinet cycling through sound effects (VU meter, spectrum, beat chase, ripple, sparkle, beat pulse) and patterns (spotlight sweep, comet, fire)">
  <br><sub>Real light engine output, drawn on a cabinet diagram and driven by synthesized music. Render it again with <code>docs/render-lights-gif.py</code>.</sub>
</p>

### Sound-reactive effects
| Effect | What it does |
|---|---|
| **VU meter** (`music`) | Loudness grows from the middle of the track, with a flash on the beat. Default for *playing*. |
| **Spectrum** | Bass lights the middle, mids the area around it, treble both ends |
| **Beat pulse** | Every light pulses together on the beat |
| **Beat chase** | Each beat launches a comet along the track |
| **Beat ripple** | Each beat sends a ring out from the middle |
| **Bass glow and treble sparkle** | Bass sets the glow, treble adds white glitter |
| **Beat flash** | White flash on the beat |
| **Sound mix** | Switches between five of these every 32 beats |

For these effects, the *speed* slider sets how easily a beat triggers. Colours step around the colour wheel with the beat in
most of them. When the game is silent for a few seconds, the lights glow gently instead of going dark.

**How it works:** the daemon captures the default audio output's monitor with `parec` (PipeWire's PulseAudio layer), at
11 kHz mono. It splits the sound into bass (below 150 Hz), mids and treble (above 2 kHz), each with automatic gain, so quiet
and loud games both work. A beat is a jump in bass energy well above its one-second average. Capture only runs while a
sound-reactive effect is in use. Lighting uses about 2% of one CPU core on the development Mac.

### Patterns
Static colour, breathe, colour loop, rainbow wave (default for *idle/attract*), comet, theatre chase, twinkle, fire,
spotlight sweep, blink, strobe, and off. These run without sound.

### Flashing
Beat flash, beat pulse, the VU meter's beat flash and strobe are all limited to **3 flashes per second**, because faster
flashing can trigger photosensitive seizures. Consider a warning sign on a public cabinet if you use them.

### Spotlights
An RGB spotlight works if WLED or OpenRGB can drive it. Add it as an output and set its position to **Spotlight**. The whole
lamp then shows one colour and follows the beat, instead of being a small slice of the strip. DMX stage fixtures and moving
heads aren't supported. The *spotlight sweep* pattern is different: it moves a soft beam along an LED strip.

### Cabinet layout
The Lights tab holds a list of **light outputs**. Each one is a WLED controller or an OpenRGB device. You can mix as many
as you like (up to 16 outputs).

- **One track.** Outputs are joined in list order into one long strip. Every frame is drawn once across the whole track and
  then split between outputs, so a rainbow runs around the cabinet and the music meter spreads over every device. Beats
  hit all of them in the same frame.
- **Per output:** a position label (marquee, left side, right side, top, control panel, underglow, speakers, spotlight, other),
  **reverse** for a strip mounted backwards, **on/off**, and an optional **own effect** (for example a steady white
  marquee while the rest follows the show). An own effect uses that profile's brightness.
- **Live preview.** A bar at the top shows each output sized by its LED count and coloured with what it is showing right now.
  Each output also shows its LED count or its error ("WLED not reachable", "device not found in OpenRGB").
- **"All other OpenRGB devices"** lights every OpenRGB device you haven't added by name, so new hardware just works.
  Two devices with the same name are listed as `Name` and `Name #2`.
- Old configs with a single controller are converted to a one-output layout on first start.

### Game events (off by default)
**Unity Spark games can't send these yet.** The support is here and tested with a stand-in game, waiting for the day they can.
Until then, use the sound-reactive effects. To turn it on, open *Game events* at the bottom of the Lights tab.

A game would drive the lights by posting small messages to the kiosk page:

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

- The ops menu's **Game events** section turns this on or off, sets whether the game's colours replace the profile
  colour (they fade over half a second), and picks the reaction and colour for each event. Each row has a **Test** button,
  and the card shows the last event received, which is handy for checking a game's integration.
- Reactions are drawn on top of whatever effect is running, across the whole track. Outputs with their own effect are left alone.
- **Security:** messages arrive from a `data:` page inside the game, so their origin is `"null"`. The kiosk page
  accepts a message only if it comes from a window inside the game frame, then forwards it to the daemon. The daemon
  checks every field and allows 40 events a second. When enabled, game events also count as player activity, so the lights switch to the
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

To change network settings, the daemon (running as `kiosk`) is allowed NetworkManager actions by a polkit rule
(`/etc/polkit-1/rules.d/50-sparkcade-network.rules`), limited to the kiosk user's own local session. The ops menu
token still guards every network request.

## Repository layout

```
install.sh                          Installer for Debian 13 / Raspberry Pi OS
tests/                              Lighting tests (fake OpenRGB and WLED, synthesized music)
docs/                               README graphics, screenshots, render-lights-gif.py (makes lights.gif)
installer/                          Auto-install USB stick: build-iso.sh, preseed, boot menus, Get-InstallerIso.ps1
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

To feed the sound-reactive effects from something other than `parec`, set `SPARKCADE_AUDIO_CMD` to a command that writes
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
  (protocols 0–3, hotplug); beat, bass, mid and treble detection on synthesized music; every effect; the flash limit; spotlights; the light engine end to end at about 30 fps;
  layouts (one continuous track across outputs, reverse, per-output effects, mixed WLED and OpenRGB, config migration).
- **Game events tested with a stand-in game:** a fake game page, nested like LỘN XỘN's bridge, sent `start`, `hit` and `color`
  through the kiosk page to a fake OpenRGB device. A message from outside the game frame was ignored. Off by
  default, because Unity Spark games can't send these messages yet.
- **Not yet tested on real hardware:**
  - `install.sh` and the Sway/Chromium session;
  - rotation;
  - real WLED and OpenRGB hardware and the `sparkcade-openrgb` service;
  - audio capture with `parec` on PipeWire, and how beat detection feels with real game music;
  - the Raspberry Pi GPIO key;
  - the mkosi image build;
  - the auto-install USB stick on a real mini PC.

## Known limitations

- The auto-install stick is x86-64 only. For a Raspberry Pi, use `install.sh` as above.
- Games depend on Unity's player host (`play-prod.struckd.com`). If Unity changes it, update `FRAME_URL` in
  `server.py` and the Chromium policy.
- Unity Play's terms apply to the games you run.

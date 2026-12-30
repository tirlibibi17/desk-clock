# Desk Clock

An analog, digital or LED desktop clock for Windows that stays on top of
other windows and lets mouse clicks pass through it.

A single-file Python tool for Windows 10 and 11, written from scratch.
Drawn with Pillow, with smooth edges, soft shadows and real per-pixel
transparency.

![Desk Clock styles](docs/clocks.png)

![icon](docs/icon_preview.png)

## Features

- **Three styles**: analog (with optional smooth sweep), digital (with the
  date), and retro LED seven-segment digits in red, green or amber.
- **Always on top, click-through**: clicks go to the window behind the clock.
  It has no taskbar button and does not show in Alt+Tab.
- **Quick edit with Ctrl**: hold Ctrl over a clock to move it, open its menu
  or resize it. Release Ctrl and it is click-through again.
- **Several clocks**, each with its own time zone, label, style, size,
  opacity and position.
- **Adjustable** size (80 to 800 px) and opacity (20 to 100 %).
- **Start with Windows** option in the menu.
- Only one copy runs at a time.

## Mouse and keyboard

### Quick edit (hold Ctrl over a clock)

A blue ring appears while Ctrl is held over a clock.

| Action                    | Effect                                   |
|---------------------------|------------------------------------------|
| Ctrl + drag               | Move the clock                           |
| Ctrl + right-click        | Open the clock's menu                    |
| Ctrl + mouse wheel        | Resize                                   |
| Ctrl + Shift + mouse wheel| Change the opacity                       |

### Global hotkeys

| Hotkey                      | Effect                                         |
|-----------------------------|------------------------------------------------|
| Ctrl+Alt+Shift+C            | Toggle edit mode (all clocks)                  |
| Ctrl+Alt+Shift+D            | Cycle analog, digital, LED                     |
| Ctrl+Alt+Shift+Up / Down    | Bigger / smaller                               |
| Ctrl+Alt+Shift+Q            | Quit                                           |

Style and size hotkeys act on the clock under the mouse, or on all clocks if
the mouse is elsewhere.

### Edit mode

Clocks become opaque with a blue ring. Drag to move, mouse wheel or +/- to
resize, Shift + wheel for opacity, right-click for the menu, Esc to lock.

### Menu

Style, LED colour, time zone (common cities, UTC, or any IANA name such as
`America/Denver`), label, seconds, smooth sweep, 24-hour, date, blinking
colon, opacity, size, new clock, close this clock, Start with Windows, quit.

## Settings

Settings are saved in `%APPDATA%\desk_clock.json`, one entry per clock:

```json
{
  "clocks": [
    {
      "x": 1650, "y": 40, "size": 200, "alpha": 0.85,
      "style": "analog", "seconds": true, "smooth": false,
      "h24": true, "date": true, "led_colour": "red", "blink": true,
      "tz": "", "label": ""
    }
  ]
}
```

`tz` is an IANA time zone name (empty = this PC's time zone). `style` is
`analog`, `digital` or `led`. Quit the clock before editing the file by hand.

## Download

Ready-made builds are on the [Releases](../../releases) page (no Python
needed):

- **DeskClock-Setup-x.y.z.exe**: installer. Installs for the current user
  without admin rights, adds a Start menu shortcut, can start Desk Clock with
  Windows, and has an uninstaller (Settings > Apps). Your settings file is
  kept when uninstalling.
- **DeskClock.exe**: portable version, just run it.

The *Source code* archives on each release are added by GitHub automatically.

### Updates

The installed version checks for a new release at startup and then once a
day while it runs, and
**Check for updates...** in the right-click menu (Ctrl + right-click a clock) checks at once (it also shows the
running version). When a new version is out, Desk Clock offers to install it,
to show what's new, or to wait. Installing downloads the installer, checks
it against the `SHA256SUMS.txt` file published with the release, installs
it with your previous choices and restarts Desk Clock. The portable version
opens the release page instead (it cannot replace itself while running).
The check goes to github.com only; when offline it stays silent.

Each release lists its changes, taken from the commit history, then the
changes of every earlier release of the same major version
(`tools/release_notes.py`). There is no need to click *Generate release
notes* when publishing: the *Release notes* workflow fills the text in.
Anything written by hand on the release page is kept under *Notes*. To
refresh an existing release: *Actions* > *Release notes* > *Run workflow*,
with its tag.

## Run from source

Requirements: Windows 10 or 11, Python 3.9+.

```
pip install -r requirements.txt
pythonw desk_clock.pyw
```

`tzdata` is needed on Windows for the time zones. Double-clicking
`desk_clock.pyw` also works.

## Build an .exe

GitHub Actions builds the exe and the installer on every push (see the
*Actions* tab, artifact `DeskClock-...`), and runs a self-test on the exe to
check that Pillow and the time zone data are bundled. Pushing a tag such as
`v1.0.0`, or publishing a release on GitHub, attaches both files to the
release. The installer script is `installer/desk_clock.iss`
([Inno Setup](https://jrsoftware.org/isinfo.php) 6).

To build it yourself:

```
pip install -r requirements.txt pyinstaller
pyinstaller --onefile --noconsole --icon desk_clock.ico --name DeskClock --collect-data tzdata --hidden-import tzdata --hidden-import zoneinfo desk_clock.pyw
dist\DeskClock.exe --selftest check.png
```

The result is `dist\DeskClock.exe`. Without `--collect-data tzdata`, every
time zone falls back to local time. If antivirus software flags the
single-file build, use `--onedir` instead of `--onefile`.

## Icon

`desk_clock.ico` (16 to 256 px) is original artwork drawn by
`tools/make_icon.py` (needs Pillow). Run it to regenerate the icon and
`docs/icon_preview.png`. A `desk_clock.ico` placed next to the script or the
exe is used for the app's dialogs.

## Limitations

- Windows only (the rendering preview works elsewhere:
  `python desk_clock.pyw --preview clock.png 200 led-green`).
- The Ctrl+Alt+Shift hotkeys fail if another app already uses them; the clock
  then shows a warning.

### Publish a release from a PC

```
python tools/new_release.py
```

The script asks which number to increase (patch, minor or major), then
publishes the release with [GitHub CLI](https://cli.github.com) (`gh`), signed
in with `gh auth login`. The release contains what is on GitHub, so push your
changes first. Add `--dry-run` to publish nothing.

## License

MIT, see [LICENSE](LICENSE).

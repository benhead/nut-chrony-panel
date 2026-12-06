# panel

Front-panel display daemon for the rack Pi: UPS (NUT), GPS/chrony and clock on
three 16x2 LCDs. Design notes live in the claude.ai project doc
`claude/front-panel-design.md`.

Status: shows live NUT, chrony and gpsd data on the LCDs. Still to come:
buttons (Mode, Light, Zone), backlight timeout and alarms, Sync LED, systemd service.

## Layout

```
src/panel/
  __main__.py       python -m panel [--config FILE] [--fake] [--console] [--debug]
  app.py            wires displays, collectors and controller; start/stop messages
  config.py         settings with defaults; optional TOML file overrides
  controller.py     redraws every second (clock first); zone toggle
  state.py          latest snapshot from each source
  model.py          snapshots (UPS, GPS, chrony), chrony state classification
  samples.py        sample snapshots for previews, demos and --fake
  sources/
    nut.py          polls upsd (LIST VAR over TCP 3493)
    chrony.py       runs `chronyc -c -n tracking`
    gpsd.py         gpsd JSON stream (TPV + SKY)
    fake.py         cycles through the sample scenarios
  render/           pure functions: snapshot -> two 16-character lines
  display/
    base.py         TextDisplay interface
    console.py      terminal stand-in for the LCDs
    lcd1602.py      HD44780 + PCF8574 driver (I2C)
    demo.py         display demo with sample data
deploy/
  panel.toml        every setting, with comments
  nut-chrony-panel.service   systemd unit
tests/              pytest: renderers, driver (HD44780 emulator), collectors
                    (fake upsd/gpsd servers, recorded chronyc output), controller
```

## Try it on a PC (Python 3.11+)

Windows (PowerShell or cmd, in the repo folder):

```
py -m venv .venv
.venv\Scripts\pip install -e ".[dev]"

.venv\Scripts\python -m pytest
.venv\Scripts\python -m panel --fake --console        # whole program, sample data
.venv\Scripts\python -m panel.render                  # every screen state, once
```

Calling the venv's own `python`/`pip` directly avoids "activating" the venv
(PowerShell often blocks activation scripts). Use Windows Terminal so σ, µ, ±
and the arrows display correctly.

### After pulling new code

The install is "editable" (`-e`): the venv points at `src/`, so pulled code
changes take effect immediately. Only a change to the dependencies in
`pyproject.toml` needs the `pip install` re-run. A git hook does that
automatically after `git pull`; enable it once per clone (PC and Pi):

```
git config core.hooksPath .githooks
```

### In VS Code

Create the venv and install as above, then open the folder in VS Code and
accept the offer to install the recommended Python extensions. Then:

- **Testing panel** (beaker icon): runs and debugs individual tests.
- **Run and Debug** (F5): "Panel (fake data, console)", "Demo (console LCDs)",
  "Preview all screens", "Tests". Breakpoints work in all of them.

If VS Code picks the wrong Python, use "Python: Select Interpreter" from the
Command Palette (Ctrl+Shift+P) and choose the one in `.venv`.

## On the Pi

```
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,pi]'      # pi = smbus2 for I2C
.venv/bin/python -m pytest
i2cdetect -y 1                            # expect 25, 26, 27 (and UU at 68 for the RTC)
```

Make a personal copy of the config outside the repo (so `git pull` never
conflicts with your edits), and change anything that differs from the defaults:

```
cp deploy/panel.toml ~/panel.toml
nano ~/panel.toml                         # only if your settings differ
```

Run it:

```
.venv/bin/python -m panel --config ~/panel.toml             # live data on the LCDs
.venv/bin/python -m panel --config ~/panel.toml --console   # live data in the terminal
```

Ctrl-C stops it and leaves "panel / stopped" on the LCDs. If a source is
unreachable the panel keeps running, logs the problem once, shows
"NO DATA"/"STALE" for that source, and recovers by itself when it comes back.

### Run at boot (systemd)

`deploy/nut-chrony-panel.service` assumes user `ben`, the repo in
`~/nut-chrony-panel` and the config in `~/panel.toml`; edit it if yours differ.

```
sudo cp deploy/nut-chrony-panel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nut-chrony-panel

systemctl status nut-chrony-panel          # running? last few log lines
journalctl -u nut-chrony-panel -f          # follow the log (Ctrl-C to stop following)
```

After `git pull`, restart it to pick up new code:
`sudo systemctl restart nut-chrony-panel`. If the unit file itself changed,
copy it again and run `sudo systemctl daemon-reload` first.

**Stop the service before running the panel or the demo by hand**
(`sudo systemctl stop nut-chrony-panel`); two programs writing to the same
LCDs garble them.

`python -m panel.display.demo` still works for testing the LCDs with sample
data (`--no-batch` for one I2C transaction per byte, `--ups/--clock/--gps`
for addresses). Your user needs to be in the `i2c` group.

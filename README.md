# panel

Front-panel display daemon for the rack Pi: UPS (NUT), GPS/chrony and clock on
three 16x2 LCDs. Design notes live in the claude.ai project doc
`claude/front-panel-design.md`.

Status: data model, screen renderers and display drivers. Data collectors,
controller and systemd service still to come.

## Layout so far

```
src/panel/
  model.py          snapshots (UPS, GPS, chrony), chrony state classification
  samples.py        sample snapshots for previews and demos
  render/
    fmt.py          fixed-width formatting, special characters
    ups.py          UPS screen
    gps.py          GPS/chrony screen
    clock.py        clock screen (one zone, Zone button toggles)
    __main__.py     terminal preview of every screen state
  display/
    base.py         TextDisplay interface
    console.py      terminal stand-in for the LCDs
    lcd1602.py      HD44780 + PCF8574 driver (I2C)
    demo.py         live demo on the LCDs or in the terminal
tests/
  test_render.py
  test_display.py   driver tests against an HD44780 emulator
```

## Try it on a PC (Python 3.11+)

Windows (PowerShell or cmd, in the `panel` folder):

```
py -m venv .venv
.venv\Scripts\pip install -e ".[dev]"

.venv\Scripts\python -m pytest
.venv\Scripts\python -m panel.render                 # every screen state
.venv\Scripts\python -m panel.display.demo --console # live demo, Ctrl-C to stop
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
- **Run and Debug** (F5): "Demo (console LCDs)", "Preview all screens", "Tests".
  Breakpoints work in all of them.

If VS Code picks the wrong Python, use "Python: Select Interpreter" from the
Command Palette (Ctrl+Shift+P) and choose the one in `.venv`.

## On the Pi

```
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,pi]'      # pi = smbus2 for I2C

.venv/bin/python -m pytest
i2cdetect -y 1                            # expect 25, 26, 27 (and UU at 68 for the RTC)
.venv/bin/python -m panel.display.demo    # live demo on the real LCDs, Ctrl-C to stop
```

Demo options: `--ups/--clock/--gps 0x..` to change addresses, `--no-batch`
for one I2C transaction per byte (fallback if a module misbehaves),
`--zone` for the local time zone. Your user needs to be in the `i2c` group
(the default `pi`-style user on Raspberry Pi OS is).

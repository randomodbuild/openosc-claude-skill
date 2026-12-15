# openosc-claude-skill

A [Claude Code](https://claude.com/claude-code) skill that lets Claude operate a **ZOYI ZT706S / ZT703S** handheld
oscilloscope-multimeter running [OpenOSC](https://github.com/bve/OpenOSC) firmware. Claude takes real measurements
while it helps you debug hardware: multimeter readings, scope captures it can *look at*, FFTs, bus decodes,
generator control and Bode sweeps.

It talks SCPI straight to the meter over Wi-Fi (through the OpenOSC ESP32 Wireless Module) or USB. No MCP server,
no desktop app, no daemon: one standard-library Python script that Claude runs when it needs a measurement.

**The whole setup costs under $100:**

| Part | Approx. cost |
| --- | --- |
| ZOYI ZT703S (50 MHz 2-channel scope + multimeter + signal generator), or the ZT706S | ~$80–90 on AliExpress |
| ESP32-C3 SuperMini for the [OpenOSC Wireless Module](https://github.com/bve/OpenOSC/wiki/Mod-ESP32-C3-Wireless-Module) | under $1 (multi-packs) |
| OpenOSC firmware and this skill | free, open source |

Write-up: [Giving Claude an oscilloscope and multimeter for under $100](https://www.randomodbuild.com/posts/claude-multimeter/).

> [!WARNING]
> **Early software, lightly tested.** All testing so far has been on a single ZT706S: 75 command checks with
> nothing connected, a generator→CH1 loopback, and one real job (mapping an unknown webcam connector, then
> confirming it on the powered board). See [Status](#status).
>
> Untested: generator output into a load, a Bode sweep, the protocol decoders on real buses, the ZT703S, the USB
> transport, and `dmm-sweep` on a live meter (it's only been run against simulated readings).
>
> Check anything that matters against another instrument. Use it at your own risk. It drives real hardware and can
> change your meter's settings.

An illustrative session (the numbers are made up):

```text
You:    The ESP32 keeps browning out on boot. Can you check the 3.3 V rail?
Claude: Put the CH1 probe on 3V3 and its ground clip on GND, then tell me when it's ready.
        [dmm vdc]  -> about 3.29 V DC
        [scope-capture --single --trig-level 3.0 --trig-slope NEG]  -> plot shows a dip at each Wi-Fi TX burst
        The rail sags during transmit bursts; more bulk capacitance near the module should fix it...
```

## What it can do

| Area | Capabilities |
| --- | --- |
| Multimeter | All 13 functions (V/mV DC/AC, A/mA DC/AC, Ω, continuity, diode, capacitance, thermocouple B/E/J/K/N/R/S/T); range, HOLD, REL, statistics; timed logging to CSV with min/max/mean; hands-free contact sweeps (touch each pad in turn, get a median per pad) |
| Oscilloscope | Channel, timebase and trigger setup (edge, pulse width, runt, rise/fall, video); Auto Setup; run/stop/single/force; waveform capture with stride or peak-detect reduction; CSV + **PNG plot** that Claude reads; 17 automatic measurements per channel; hardware frequency counter |
| FFT | Reads the on-screen spectrum (window, averaging, THD); lists the top peaks; CSV + PNG |
| Protocol decoder | UART, I2C, SPI, CAN/CAN FD, LIN, RS-232, RS-485/422, DMX512, 1-Wire, Modbus RTU, WS2812, NEC IR, MDIO; configure and export decoded events |
| Signal generator | Sine, square, triangle, half-sine, positive sine, ramp; frequency, amplitude, duty; arbitrary waveforms from a math expression or CSV |
| Bode analyzer | Frequency-response sweeps with a gain/phase table, −3 dB detection, CSV + log-scale plot |
| Device | Screenshots (PNG), files on the meter (list/download/delete, gunzip), all `SYST:SET` settings, every instrument menu row, key presses, remote lock, raw SCPI with error-queue checks |

`SKILL.md` also gives Claude:
- safety rules: the USB port is not isolated from the probes, mains handling, generator output only when the
  wiring is known, no calibration or Recovery without asking;
- a measurement playbook: rails and ripple, signal integrity, intermittent faults, unknown serial lines, shorts,
  current draw, filters;
- guidance on interpreting results (OL, clipping, ADC resolution, shared sample rate).

[`reference.md`](skills/openosc/reference.md) is a condensed SCPI reference for OpenOSC 0.23.18. It was built from
the OpenOSC wiki, the firmware docs and the firmware source, and marks every format that was verified on real
hardware.

## Requirements

- A ZOYI ZT706S or ZT703S running OpenOSC (developed against **0.23.18**). See
  [docs/hardware-setup.md](docs/hardware-setup.md).
- For Wi-Fi: the OpenOSC ESP32-C3/S3 Wireless Module, in Station mode, with **Wi-Fi SCPI** enabled in its web admin
  (Services tab). Otherwise use USB (`--usb`) in the 200/100 performance profile.
- Python 3.8+ (the macOS system `python3` is fine). No packages to install.
- Claude Code.

## Install

**As a plugin** (from inside Claude Code):

```text
/plugin marketplace add randomodbuild/openosc-claude-skill
/plugin install openosc@openosc-claude-skill
```

**Or as a personal skill:**

```bash
git clone https://github.com/randomodbuild/openosc-claude-skill.git
cd openosc-claude-skill
./install.sh          # symlinks skills/openosc into ~/.claude/skills/openosc
```

Then point it at the meter once (optional: `openosc.local` is tried by default):

```bash
export OPENOSC_HOST=192.168.1.50     # or pass --host each time
python3 ~/.claude/skills/openosc/openosc.py info
```

## Using it

Ask Claude about the hardware in front of you: "what frequency is this PWM?", "is the 5 V rail noisy?",
"decode the UART on CH1", "sweep this filter from 10 Hz to 100 kHz". It tells you where to put the probes, runs
the meter and interprets the results.

You can also use the script on its own:

```bash
O=~/.claude/skills/openosc/openosc.py
python3 $O info
python3 $O dmm vdc -n 10 -i 0.5
python3 $O scope-setup --auto
python3 $O scope-capture --single --trig-level 1.6
python3 $O scope-fft --show FFT --source 1
python3 $O decode --protocol UART --set UART:BAUD=115200
python3 $O gen --func SIN --freq 10kHz --amp 2 --on
python3 $O bode run --start 20 --stop 200k --density 10
python3 $O screenshot
python3 $O raw '*IDN?' 'SYST:CAP?'
```

Captures, plots and logs go to `~/openosc-captures/` (override with `OPENOSC_OUT` or `-o`).

## Safety

**The meter's USB port is not isolated from its inputs.** With USB connected to a computer, the probe ground is
the computer's ground. Never measure mains-powered or non-floating circuits with USB connected. Over Wi-Fi on
battery the meter floats, which is the main reason this skill defaults to Wi-Fi. Claude cannot see or move your
probes, so check the connections yourself.

## Status

**Experimental.** Three rounds of testing so far, all on one ZT706S (OpenOSC 0.23.18, Wi-Fi).

**1. Command checks (75, nothing connected).** These confirm the meter accepts each command and the script parses
its replies. They covered:
- switching screens;
- every DMM function;
- the capture modes, FFT, UART and I2C decoder setup;
- generator settings and arbitrary-waveform upload;
- Bode setup, settings, menus, files and screenshots.

**2. Generator loopback (one real signal).** The generator output was clipped straight to the CH1 probe (1X):

| Generator setting | Scope result |
| --- | --- |
| 1 kHz sine, 3 V | 999.8 Hz (counter 1.003 kHz), 3.07 Vpp, swinging 0 to +3.0 V; clean sine plot |
| 1 kHz square, 25 % duty | 999.9 Hz, duty 25.0 %, 3.2 Vpp |
| 10 kHz / 100 kHz / 1 MHz sine | 10.01 kHz / 99.99 kHz / 999.9 kHz, 3.1–3.3 Vpp |

The multimeter, with its leads held on the same 1 kHz sine, agreed with the scope:

| Measurement | Multimeter | Scope |
| --- | --- | --- |
| DC level | 1.481 V | mean 1.51 V |
| AC rms | 1.028 V | AC rms 1.04 V (within ~1–2 %) |

The loopback also exposed a bug, now fixed. At fast timebases, captures were taking the whole acquisition memory
instead of the on-screen window. `--record` still gets the whole memory.

**3. First real job: wiring up a salvaged laptop webcam with no datasheet.** In another Claude Code session, the
skill was used to work out the module's 6-pin connector:
- `dmm cont` found the ground pad;
- diode-mode readings on each pad, in both lead polarities, picked out VCC (lowest drop, ~1.8 V) and a matched
  pair (~2.29 V each, identical) for USB D+/D−. The remaining pads were the microphone;
- capacitance returned NAN on every pad (the meter shows "NO VALUE"), so it was dropped;
- the user's hands were busy holding the leads, so that session wrote a small logger: wait for the leads to be
  open, detect each contact, log its median. That's now built in as `dmm-sweep`;
- powered from 3.3 V, the VCC pin read a steady 3.288 V and one data pin went high, which is how a USB device
  signals its presence (that pin is D+);
- wired to a USB cable, the module enumerated on a Mac as a Realtek USB 2.0 camera at 480 Mb/s.

So the pinout worked out from unpowered diode readings was correct.

Not tested at all:
- `dmm-sweep` on a live meter (that session used its own version of the logger);
- generator output into a load;
- a complete Bode sweep;
- decoding real bus traffic;
- the ZT703S;
- the USB transport.

OpenOSC itself also lists ZT706S Bode and AWG output as untested. Reports and PRs are welcome.

## Related projects

- [bve/OpenOSC](https://github.com/bve/OpenOSC): the firmware this builds on.
- [fletto2/zoyi_gui](https://github.com/fletto2/zoyi_gui): a full desktop app for these meters. It has an optional
  HTTP MCP server (status, mode, DMM read/log, scope measurements, screenshot, raw SCPI). That server needs the app
  running and connected over USB, and it doesn't expose waveform transfer. This skill works over Wi-Fi without
  any app and covers waveforms, FFT, decoding, Bode and AWG.
- [Fyfar/openosc-panel](https://github.com/Fyfar/openosc-panel): a browser control panel, also served by the
  Wireless Module.
- [warpreality/openosc-mcp](https://github.com/warpreality/openosc-mcp) and
  [larszu/lz-openosc-desk](https://github.com/larszu/lz-openosc-desk): other OpenOSC agent bridges (an MCP server,
  and a desktop app with MCP).

## License

MIT. Not affiliated with ZOYI or the OpenOSC project.

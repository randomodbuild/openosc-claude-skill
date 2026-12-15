---
name: openosc
description: Control a ZOYI ZT706S/ZT703S oscilloscope-multimeter running OpenOSC firmware over Wi-Fi (ESP32 Wireless Module) or USB to take real measurements - multimeter readings (V, A, Ω, continuity, diode, capacitance, thermocouple), oscilloscope captures with plots and automatic measurements, FFT spectra, protocol decoding (UART, I2C, SPI, CAN, LIN, RS-232/485, 1-Wire, Modbus, WS2812, IR, MDIO, DMX512), signal generator and arbitrary waveforms, Bode frequency-response sweeps, screenshots, files and device settings. Use whenever the user asks to measure, probe, check a voltage/rail/signal, debug or diagnose hardware, or mentions the meter, scope, oscilloscope, multimeter, signal/function generator, ZT706S, ZT703S, ZOYI or OpenOSC.
---

# OpenOSC instrument control (ZOYI ZT706S / ZT703S)

> **Experimental.** Checked on one ZT706S: every command is accepted, the generator→CH1 loopback matched, and one
> real job (mapping an unknown webcam connector with continuity, diode mode and DC volts) came out right. Much is
> still untested (see README). When a result matters (a safety decision, or a value someone will act on), say so and
> suggest the user confirm it on the meter's screen or with another instrument.

Everything goes through one stdlib-only Python script that sits next to this file:

```bash
python3 <this skill's directory>/openosc.py <command> [options]
```

If the skill was installed with `install.sh`, the path is `~/.claude/skills/openosc/openosc.py`.
Run `openosc.py <command> -h` for every option. Full SCPI and menu/settings tables: [reference.md](reference.md).

## Connection

- Default target: `openosc.local`, raw SCPI on TCP port 5025. The last working IP is cached in
  `~/.config/openosc/config.json`. `--host <ip>` or `OPENOSC_HOST` overrides it.
- Nothing runs in the background: each command connects, works and disconnects.
- `--usb [port]` uses the USB serial port instead. USB data needs the 200/100 performance profile, and an open
  USB serial session blocks Wi-Fi SCPI.
- If it can't connect: the meter may be off or asleep, the Wireless Module may be off (hold MENU → Wireless Module →
  Power → Station), the computer may be on another network, or **Wi-Fi SCPI** may be off in the module's web admin
  (`http://openosc.local/` → Services). "Connection refused" means SCPI is off or USB holds the session.
- Start any session with `info` to confirm the link, the model, the active screen and the generator state.

## Safety: say these out loud to the user when relevant

1. **The meter's USB port is not isolated from the probe inputs.** If USB is plugged into a computer, the probe
   ground is the computer's ground. Never measure mains-powered or non-floating circuits (outlets, car
   electrics, mains equipment) with USB connected. Over Wi-Fi on battery the meter floats, which is the safe
   way. If the user is on USB and wants to measure something risky, stop and tell them to unplug it.
2. Mains: respect the meter's CAT ratings and voltage limits. For anything at mains voltage, the user handles the
   probes and you only read the numbers. Tell them to use the multimeter jacks, not the scope BNC with a 1X probe.
3. Only turn on the generator output (`gen --on`) when the user has said what it is wired to. Turn it off when
   finished. Default to 1–3 V.
4. Never run calibration (`SYST:CAL:*`), `SYST:REC` (reboots into Recovery), firmware upload or file deletion
   unless the user explicitly asks.
5. Changing the meter's screen (`mode`, or any dmm/scope command, which switches automatically) is fine. The
   user may be looking at the meter, so mention it when you switch.

## The user does the probing, you do the instrument

You can't move probes. Tell the user exactly what to connect, then measure. For example: "Black lead on COM to
the board's GND, red on V/Ω to the 3V3 pin, then tell me when it's in place." Ask them to confirm before you
read. Readings taken while leads are being moved are garbage.

Jacks and inputs:
- **DMM:** COM + V/Ω for volts, ohms, continuity, diode, capacitance, mV and thermocouple. COM + mA or A for
  current, in series with the circuit, never across a supply.
- **Scope:** CH1 and CH2 BNC. Know the probe's 1X/10X switch and set `--ch1-probe 10` to match, or every voltage
  is 10× off.
- **Generator:** the output jack.

## Commands

| Task | Command |
| --- | --- |
| Link and state | `info` |
| Screen | `mode scope` · `mode dmm` · `mode gen` |
| One DMM reading | `dmm vdc` (functions: `vdc vac mvdc mvac adc aac madc maac res cont diode cap temp`) |
| Logging | `dmm vdc -n 60 -i 1 --csv` (60 readings, 1 s apart; prints stats; CSV saved) |
| Hands-free probing | `dmm-sweep diode --labels pad1,pad2,pad3` (the user touches each point in turn and lifts between; each contact's median is logged and printed live). Also `res`, `cont`, `vdc`; `--contacts N`, `--idle 8`, `--csv` |
| Range / REL / HOLD | `dmm vdc -r auto` · `dmm vdc -r 2` · `--rel on` · `--hold on` · `dmm-status` · `dmm-stats [--reset]` |
| Scope settings | `scope-status` |
| Configure scope | `scope-setup --ch1-scale 1 --ch1-coupling DC --ch1-probe 10 -t 1ms --trig-source CHAN1 --trig-level 1.5 --trig-slope POS --trig-sweep AUTO` |
| Auto Setup | `scope-setup --auto` |
| Capture | `scope-capture` (the on-screen window: prints stats and measurements, saves CSV and PNG plot). `--record` gets the whole acquisition memory, which at fast timebases is far longer than the screen |
| Catch an event | `scope-capture --single --wait 20 --trig-level 1.2 --trig-sweep NORM` (add `--hold` to freeze it on screen) |
| Glitches | `scope-capture --peak -p 2000` (min/max per bucket: narrow spikes survive decimation) |
| Measurements | `scope-meas [--record] [-c 1]` (freq, period, Vpp, amplitude, rms, AC rms, mean, top/base, duty, edges, hardware counter) |
| Spectrum | `scope-fft --show FFT --source 1` (top peaks, CSV and PNG). Put the view back with `menu set display VIEW Y-T` |
| Decode a bus | `decode --protocol UART --set UART:BAUD=115200 --set THR:CHAN1=1.65` · `decode --protocol I2C --set I2C:SDA=CHAN1` · `decode --off` |
| Generator | `gen` (status) · `gen --func SIN --freq 1kHz --amp 2 --on` · `gen --func SQU --duty 25` · `gen --off` |
| Arbitrary wave | `gen-arb --expr 'sin(2*pi*x)+0.3*sin(6*pi*x)' --points 200 --autoscale --freq 1kHz` (ZT706S: 20–255 points; ZT703S: 2–1024) |
| Bode sweep | `bode run --start 20 --stop 200k --density 10 --settle 50 --averages 1` → table, −3 dB, CSV and PNG · `bode data` · `bode exit` |
| Screenshot | `screenshot` (PNG; open it with Read to see the meter's screen) |
| Files on meter | `files list` · `files get CAPTURES/CAP00001.CSV.GZ --gunzip` · `files delete ...` (ask first) |
| Settings | `settings list --values` · `settings get display.brightness` · `settings set display.brightness 80` |
| Menu rows | `menu rows display` · `menu options display MATH` · `menu set display MATH CH1-CH2` · menus: `display chan1 chan2 acq meas dmm bode` |
| Front panel | `key F1` · `key MENU 1200` · `remote on/off` (locks the keys) |
| Anything else | `raw '*IDN?' 'CHAN1:FCNT?'` (queries print replies; blocks save with `-o file`) · `errors` |

Output files go to `~/openosc-captures/` (or `-o path`, or `OPENOSC_OUT`). **Always open the PNG plots with
Read**: looking at the waveform shape (ringing, overshoot, glitches, clipping, noise) is the point of capturing it.

**ZT703S note:** `gen --amp` (`SOUR:VOLT`) is ZT706S-only. On the ZT703S, set levels with
`raw 'SOUR:LEV:PROF ...'`, `SOUR:LEV:LOW` and `SOUR:LEV:HIGH` (see reference.md). Its generator limits are also lower.

## Measurement playbook

- **Supply rail check:** `dmm vdc` for the DC value. Then look for ripple and noise with
  `scope-setup --ch1-coupling AC --ch1-scale 20mV -t 1ms` + `scope-capture`. Report Vpp ripple and its
  frequency: 100/120 Hz means mains rectification, tens to hundreds of kHz means switching-regulator ripple.
- **Is a signal there / what frequency:** `scope-setup --auto`, then `scope-meas`. `counter_Hz` comes from the
  hardware counter and is the most precise.
- **Digital signal integrity:** use a fast timebase on a single edge
  (`-t 100ns --trig-level <mid> --single`). Check overshoot, ringing and rise time against the logic thresholds
  (3.3 V CMOS: VIL ≈ 0.8 V, VIH ≈ 2.0 V).
- **Intermittent fault:** `--trig-sweep NORM` or `--single` with the trigger just past normal levels, or
  `TRIG:MODE PULS`/`RUNT` (see reference) for glitches or runt pulses. Long `dmm` logs with `--csv` catch drift.
- **Unknown serial line:** capture it, read the shortest pulse width (1/width ≈ baud), then
  `decode --protocol UART --set UART:BAUD=<rate>`. Try common rates (9600, 19200, 38400, 57600, 115200, 1M).
- **Continuity and shorts:** with power OFF, `dmm cont` / `dmm res`. Supply rail to GND should not be near 0 Ω,
  though a few Ω to hundreds of Ω can be normal with big capacitors (the reading climbs as they charge).
- **Unknown pinout / salvaged module (power OFF):** have the user put the black lead on a known ground (shield,
  big copper pour, mounting hole). Find GND pads with `dmm cont`. Then run `dmm-sweep diode --labels ...` with the
  red lead on each pad, and again with the leads reversed. Typical reading: VCC shows the lowest forward drop
  (it reaches the most protection diodes). A data pair (USB D+/D−, I2C SDA/SCL) gives two near-identical readings.
  OL in both directions means unconnected, or behind a cap or series part. `dmm-sweep` lets the user keep both
  hands on the leads instead of typing between points. Say what you infer, and how confident you are, before
  anyone powers the part.
- **Current draw:** the meter goes in series. Start on `adc` (A jack) before trying `madc` to avoid blowing the
  mA fuse.
- **Filters and amplifiers:** `bode run`. Wiring: generator out → circuit input AND CH1; circuit output → CH2.
  OpenOSC lists Bode as untested on ZT706S hardware, so sanity-check one point with a manual `gen` + `scope-meas`.

## Interpreting results

- `OL` = overload or open circuit (the meter reports 1E+9). For resistance or continuity, that means open.
- `n/a` = not measurable on this capture, e.g. frequency with fewer than ~2 periods on screen. Change the timebase.
- "clipped" or samples at the ADC rail: the waveform runs off screen, so the extremes are wrong. Increase V/div
  or fix the offset.
- The multimeter's mV functions report as `VOLT` and its mA functions as `CURR`. You chose the function, so you
  know which jack the user needs. Values are always in base SI units (V, A, Ω, F, °C).
- Capacitance can return NAN / `-230` with "NO VALUE" on screen when there's nothing measurable (tiny or no
  capacitance, or the meter still settling). Treat it as "no reading", not as 0.
- HOLD blocks function and range changes. The script releases HOLD automatically when you change function.
- The scope ADC is 8-bit, about 25 codes per division. Small signals on a large V/div are coarse: lower V/div to
  resolve them. Expect ~±1 code of noise.
- With both channels on, sample rate and depth are shared. Turn off the unused channel (`--ch2 off`) for more
  of both.
- With the inputs open and nothing connected, the scope shows tens of mV of noise. That's normal.
- ZT706S generator: verified by loopback, `SOUR:VOLT 3` gives a waveform swinging about **0 to +3 V (3 Vpp, centred
  near +1.5 V)**, not ±3 V. Remember this DC offset when you drive circuits.

## Gotchas

- Profiles: the scope screen identifies as `DS1052` and the DMM screen as `XDM1041`. DMM commands only work on the
  DMM screen and scope commands on the scope screen; the script switches for you. Generator, file, settings and
  decoder commands work on either.
- Over USB, switching screens re-enumerates the port: the script stops and asks you to re-run the command.
- Compound `;:` SCPI messages are unreliable over Wi-Fi. Send one command at a time (the script does).
- Duty can only be set while `SQU` is selected. Bode setup rows are choice lists (the script picks the nearest
  value).
- `scope-capture` transfers 4000 points per channel by default. `-p 0` gets the full record (up to 512k points),
  which is slow over Wi-Fi.
- In RUN, a capture waits for a fresh acquisition: at slow timebases that takes the full record time.
- If replies get out of step, run `errors` and retry. A timeout usually means the link dropped or you're on the
  wrong screen.

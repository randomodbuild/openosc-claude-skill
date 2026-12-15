# OpenOSC SCPI reference (ZT706S, firmware 0.23.18)

Condensed from the OpenOSC wiki (SCPI-Reference, USB-and-Remote-Mode), `docs/SCPI_DESKTOP.md`,
`docs/SCOPE_TRIGGERS.md` and `docs/AWG.md` at tag v0.23.18. Items marked ✓ were verified on a ZT706S with OpenOSC 0.23.18 over Wi-Fi.
Use `openosc.py raw '<cmd>'` for anything the script has no subcommand for.

## Syntax and errors

- Short and long forms, case-insensitive, LF terminated. Units accepted: Hz/kHz/MHz, V/mV/uV, s/ms/us/ns, %.
- Send one command per line. ✓ Compound `CMD;:CMD` messages misbehaved over Wi-Fi.
- Replies: one ASCII line, or an IEEE 488.2 definite block `#<n><len><data>` followed by LF.
- A failed query replies `NAN` and queues an error. Read errors with `SYST:ERR?` until `0,"No error"`.
- Error codes:

  | Code | Meaning |
  | --- | --- |
  | -113 | Unknown command, or a command for the inactive profile. |
  | -200 | Execution error, e.g. a DMM switch while busy (retry). |
  | -221 | Not possible in the current state. |
  | -222 / -224 | Bad value / bad keyword. |
  | -230 | No data yet. |
  | -241 | Hardware missing (other model's command). |
  | -203 | Not allowed over wireless (firmware upload). |

## Profiles and screens

- `*IDN?` → `OpenOSC,<profile>,<serial>,<version>`. ✓ The profile is `DS1052` on the scope screen and `XDM1041` on the
  multimeter screen.
- `SYST:MODE SCOPe|DMM|GENerator` changes the screen. Over USB it re-enumerates the port (reconnect after it); Wi-Fi
  keeps the session. ✓ `*OPC?` returns after about 1.7 s.
- `SYST:PAR ON|OFF`, `SYST:PAR?`: parallel mode serves the scope, DMM and generator in one session.
  - It keeps the profile that was active when you turned it on.
  - Prefix DMM commands with `DMM:` (`DMM:CONF:VOLT:DC`, `DMM:READ?`, `DMM:AUTO`, `DMM:RANG 2`); `SYST:DMM:...`
    needs no prefix.
  - In the scope profile, `AUTO` means AUToscale.
  - A DMM operation holds that session's next command for up to 8 s.
- Generator, file, settings, decoder and `SYST:` commands work in either profile.

## Common / system

| Command | Notes |
| --- | --- |
| `*IDN?`, `*CLS`, `*ESR?`, `*STB?`, `*OPC?`, `*WAI` | `*OPC?` waits for DMM operations, single captures and generator frames. |
| `SYST:ERR?` | Error queue. |
| `SYST:CAP?` ✓ | `MODEL=ZT706S,FW=0.23.18,CHAN=2,REC=524288,GEN=SERIAL,DMM=66000,INTL=AUTO,PAR=1,UPL=1,INST=1,DATA=WAVE;ENV;VIEW;MEAS;SPEC;BODE;DEC;CONT;MENU;LOOKS;BODECTL,CAL=ZERO;GAIN;INT` |
| `SYST:REM ON\|OFF`, `SYST:REM?` | Remote mode locks the keys; holding MENU on the meter also exits. |
| `SYST:KEY <key>[,<ms>]` | Press a panel key. Keys: F1–F4, MENU, MODE, AUTO, HOLD, REL, arrows (names as on the panel). `*OPC?` waits for it. |
| `SYST:CLOC:MODE 200\|280\|360` | Performance profile. USB data only works at 200. |
| `SYST:WIRE:STAT?` | Wireless link counters. |
| `SYST:WIRE:RSSI?` ✓ | `wifi_dBm,ble_dBm,ap_clients`, e.g. `-67,NAN,0`. |
| `SYST:STALl?`, `SYST:BOOT?` | Diagnostics. |
| `SYST:POW:TIM[?]` | Auto power-off in minutes: 0, 15, 30, 60. |
| `SYST:DISP:TIM[?]` | Backlight timeout in s: 0, 30, 60, 120. |
| `SYST:DISP:DIM[?]` | Dimmed brightness in %: 0–25. |
| `DISP:DATA?` / `HCOP:DATA?` ✓ | Live screen as BMP, 320×240, 16-bit. |
| `SYST:SET? "path"`, `SYST:SET "path",value`, `SYST:SET:KEYS? "path"[,start]` ✓ | Settings (table below). |
| `SYST:REC` | **Reboots into Recovery.** Only if the user asks. |
| `SYST:CAL:*` | **Calibration.** Only if the user asks; see the wiki Calibration page. |
| `MMEM:UPL:*`, `SYST:REC:INST` | Firmware upload. USB only. |

## Multimeter (DMM profile)

| Command | Notes |
| --- | --- |
| `CONF:VOLT:DC\|AC`, `CONF:MVOL:DC\|AC`, `CONF:CURR:DC\|AC`, `CONF:MCUR:DC\|AC`, `CONF:RES`, `CONF:CONT`, `CONF:DIOD`, `CONF:CAP`, `CONF:TEMP` | Select the function. Follow with `*OPC?`. |
| `FUNC?` ✓ | Returns `"VOLT"`, `"VOLT AC"`, `"CURR"`, `"CURR AC"`, `"RES"`, `"CONT"`, `"DIOD"`, `"CAP"`, `"TEMP"`. The mV functions report `"VOLT"`. |
| `READ?` | Next new reading; waits up to 2 s. |
| `MEAS?` / `FETC?` | Latest reading; respects HOLD and REL. ✓ Overload or open replies `1E+9`. |
| `AUTO`, `RANGE <n>` | Auto range, or manual range index 1..n. |
| `SYST:DMM:RANG:LIST?` ✓ | `count,fullscale1,...`; V DC gives `4,6.6,66,660,1000`. |
| `SYST:DMM:RES?` ✓ | `function_code,value,status,secondary,secondary_qty,range_index,range_mode(1 auto/0 manual/-1),hold,rel,sequence,timestamp_us`. Status 6 = overload, 14 = no number shown. |
| `SYST:DMM:STAT?` | `count,min,max,avg,quantity,sequence`. |
| `SYST:DMM:STAT:RES` | Reset the statistics. |
| `SYST:DMM:HOLD ON\|OFF`, `SYST:DMM:HOLD:MODE MAN\|DEL\|STAB\|AUTO` | Also `:DEL` (1–60 s), `:STAB`, `:BAND`, `:REAR`, `:COUN`, `:ARM`, `:STAT?`. |
| `SYST:DMM:REL ON\|OFF` | Relative mode. |
| `SYST:DMM:PACK?` | Raw meter-chip packet in hex. |
| `SYST:DMM:TEMP:TYPE B\|E\|J\|K\|N\|R\|S\|T` | Thermocouple type; ✓ default K. |
| `SYST:DMM:TEMP:CJUN <°C>\|NONE` | Manual cold junction, −50 to 100. |
| `SYST:DMM:TEMP:UNIT C\|F` | Screen unit only; SCPI always reads °C. |
| `SYST:DMM:CONT[?] WARNING\|WARNDC\|WARNAC\|WARNCOLOR` | Voltage warning: on/off, DC threshold (✓ default 60 V), AC threshold (✓ default 30 V), color. |
| `SYST:DMM:CONT <row>,<v>` | DMM menu rows, listed below. |

ZT706S DMM: 66,000 counts. On the test unit `adc` read 2 mA with nothing connected, which is offset/noise; treat
readings in the low mA on the A range as zero.

## Oscilloscope (scope profile)

| Command | Notes |
| --- | --- |
| `RUN`, `STOP`, `SING`, `TFORce` | Capture control. `SING` sets the sweep to SING; restore it afterwards with `TRIG:SWE AUTO`. |
| `TRIG:STAT?` ✓ | `TD` (triggered), `AUTO` (free-running), `WAIT` (armed), `STOP` (held), `RUN`. |
| `AUToscale` | Auto Setup. `SYST:SET "scope.keys.keep_offset",ON` keeps the 0 V positions. |
| `CHAN<n>:DISP ON\|OFF`, `:COUP DC\|AC\|GND`, `:PROB 1\|10\|50\|100\|500\|1000\|10000`, `:SCAL <V/div>`, `:OFFS <V>` | Channel settings; all queryable. |
| `TIM:SCAL <s/div>`, `TIM:OFFS <s>` | Timebase (snaps to steps) and horizontal position. |
| `ACQ:MDEP <pts>`, `ACQ:MDEP?`, `ACQ:SRAT?`, `ACQ:ROLL`, `ACQ:INT ON\|OFF\|AUTO`, `ACQ:INT:STAT?` | Acquisition. ✓ Depth 32768 per channel with both channels on, 3.2 MSa/s at 1 ms/div. ZT706S interleaves CH1 alone up to 280 MSa/s. |
| `ACQ:SETT?` ✓ | One line, `\|`-separated. |
| `ACQ:STAT?` ✓ | `trig_stat\|sweep\|srate\|int_state\|progress\|ch1_cnt\|ch2_cnt\|cnt_quality\|remote`. |
| `CHAN<n>:FCNT?`, `MEAS:FCNT?`, `MEAS:FCNT:QUAL?` | Hardware frequency counter. Quality reads e.g. `CLEAN,0`. |

`ACQ:SETT?` field order: `TIM:SCAL`, `TIM:OFFS`, `TRIG:EDGE:SOUR`, `TRIG:EDGE:SLOP`, `TRIG:EDGE:LEV`, `TRIG:EDGE:NREJ`,
`TRIG:POS`, `ACQ:MDEP`, `ACQ:ROLL`, `ACQ:INT`, then CH1 `DISP COUP PROB SCAL OFFS`, CH2 `DISP COUP PROB SCAL OFFS`,
then `TRIG:MODE`, `TRIG:WHEN`, `TRIG:TIME:LOW`, `TRIG:TIME:UPP`, `TRIG:LEV:LOW`, `TRIG:LEV:HIGH`.

### Triggers

Every trigger setting also accepts a query.

| Command | Values |
| --- | --- |
| `TRIG:MODE` | `EDGE`, `PULS` (pulse width), `RUNT`, `SLOP` (rise/fall time), `VID` |
| `TRIG:SWE` | `AUTO`, `NORM`, `SING` |
| `TRIG:EDGE:SOUR` | `CHAN1`, `CHAN2` |
| `TRIG:EDGE:SLOP` | Edge slope |
| `TRIG:EDGE:LEV` | Level in V; also the threshold for PULS |
| `TRIG:EDGE:NREJ` | `ON`, `OFF` |
| `TRIG:POS` | Trigger position |
| `TRIG:POL` | `POS`, `NEG` (PULS, RUNT, SLOP) |
| `TRIG:WHEN` | `ANY`, `LESS`, `GRE`, `INS`, `OUTS` |
| `TRIG:TIME:LOW`, `TRIG:TIME:UPP` | Time limits, e.g. `50us` |
| `TRIG:LEV:LOW`, `TRIG:LEV:HIGH` | Band edges for RUNT and SLOP |
| `TRIG:VID:STAN` | `PAL`, `NTSC` |
| `TRIG:VID:SYNC` | `FIEL`, `ODD`, `EVEN`, `ALIN`, `LINE` |
| `TRIG:VID:LINE` | Line number |

Example, positive pulses shorter than 50 µs on CH1:
`TRIG:MODE PULS`, `TRIG:EDGE:SOUR CHAN1`, `TRIG:POL POS`, `TRIG:EDGE:LEV 1.65V`, `TRIG:WHEN LESS`,
`TRIG:TIME:UPP 50us`, `SING`.

### Waveform transfer

| Command | Notes |
| --- | --- |
| `WAV:SOUR CHAN1\|CHAN2`, `WAV:MODE RAW`, `WAV:FORM BYTE` | Source and format. |
| `WAV:STAR <i>`, `WAV:STOP <i>` | Window, 1-based. ✓ Defaults 1..depth. |
| `WAV:POIN <n>` | Return at most n points by stride; 0 = all. `WAV:POIN:MODE STR\|PEAK`. |
| `WAV:PRE?` ✓ | `format,type,points,count,xinc,xorigin,xref,yinc,yorigin,yref`, e.g. `0,0,32768,1,3.1e-7,-2.539e-3,0,1.828e-2,0,128`. |
| `WAV:DATA?` ✓ | Block of unsigned bytes for `WAV:SOUR`. |
| `WAV:FRAM?` ✓ | All enabled channels from one acquisition. Payload: `seq,nch\n`, then `CHANn,<preamble>\n` per channel, then the data in the same order. Preamble type 0 is one byte per point; type 1 (PEAK) is min,max byte pairs. |
| `WAV:VIEW? [buckets]` ✓ | Min/max preview of the window, 100–1024 buckets (default 320). Releases the record quickly. |
| `WAV:ENV? [buckets]` | Min/max over the whole acquisition (default 1500). |
| `WAV:SNAP`, `WAV:SEQ?`, `ACQ:FRAM?` | Release the held frame / frame numbers. |

In RUN, `FRAM?`, `VIEW?` and `ENV?` wait for a fresh acquisition, which can take up to the record duration plus
about 1 s (as much as 251 s at the slowest timebase). Otherwise they reply `NAN` + `-230`.

Conversion: **V = (byte − yref − yorigin) × yinc** and **t = (i − xref) × xinc + xorigin**.
✓ Results matched the meter's own min/max to the code.

### Measurements

`WAV:MEAS? SCR|REC` ✓ (screen window or full record) for `WAV:SOUR`. Reply fields:

`frequency_Hz, peak_to_peak_V, rms_V, period_s, mean_V, min_V, max_V, ac_rms_V, duty_pct, rising_edges, reserved,
counter_Hz, amplitude_V, top_V, bottom_V, clipped(0/1), frequency_source(NONE|EDGE|SPEC|CNT|CNT?)`

Unavailable values read `NAN`.

### FFT

`WAV:SPEC?` ✓ needs the FFT view on screen (`DISP:CONT VIEW,2` for FFT, `3` for Y-T+FFT; `0` returns to Y-T). The
payload is the line `revision,CHANn,bins,binHz,peakHz,voltsPerCode,window,averaged` + LF, then `bins` float32 LE
magnitudes in ADC codes. Multiply by voltsPerCode for volts. ✓ The FFT spans 0 to about Fs/2.

| Option | Values |
| --- | --- |
| `FFTSOURCE` | Off, CH1, CH2 |
| `FFTWINDOW` | Rectangular, Hann, Hamming, Blackman |
| `FFTSCALE` | e.g. dBFS |
| `FFTDC` | Show DC bin |
| `FFTFULLRATE` | Full-rate FFT |
| `FFTAVERAGE` | Off, 4, 16, 64 |
| `FFTTHD` | THD readout, H2–H5 |

### Scope actions

`ANAL:ACT CENTERCHANNELS|RESETPAN|TRIGGERMIDPOINT|ARMSINGLE|SAVECSV|SAVERAW`. Saved files go to `/openosc/CAPTURES`
as `.CSV.GZ` or `.RAW.GZ`.

## Protocol decoder (either profile; results need scope captures)

| Command | Notes |
| --- | --- |
| `DEC:PROT <p>` | `UART I2C SPI LIN CAN CANFD RS232 RS485 DMX512 ONEWIRE MODBUS WS2812 IR MDIO`. Selects the protocol and turns the decoder on. |
| `DEC:PROT OFF`, `DEC:STAT ON\|OFF` | Off, or toggle using the last protocol. |
| `DEC:STAT?`, `DEC:PROT?` | Current state. |
| `DEC:RES?` ✓ | Summary: status, protocol, events, ... `NAN` + `-230` while not ready. Status `ac_coupled` means set that input to DC. |
| `DEC:DATA?` ✓ | Events as CSV v2 (DMX512: v3). `#` comment lines, then a header with `event_index ... kind,status,flags,id_hex,data_hex,data_ascii,crc_*,ack ...`. |
| `DEC:SAVE`, `DEC:SAVE?` | Save on the device (`"BUSY"`, then the path). |

Decoder settings (`DEC:<key> <value>`; the script's `--set KEY=VALUE`):

| Protocol | Settings and defaults |
| --- | --- |
| UART | `UART:BAUD` 50–20M (115200), `UART:BITS` 5–9, `UART:PAR NONE\|EVEN\|ODD\|MARK\|SPAC`, `UART:STOP 1\|1.5\|2`, `UART:BITO LSBF\|MSBF`, `UART:POL NORM\|INV`, `UART:SOUR CHAN1\|CHAN2` (shared single-ended source) |
| RS-232 | `RS232:THR` −25 to 25 V |
| RS-485 | `RS485:SOUR DIFF\|CHAN1\|CHAN2` (DIFF = CH1 − CH2), `RS485:POL`, `RS485:THR` ±400 V |
| I2C | `I2C:SDA CHAN1\|CHAN2` (SCL on the other channel) |
| SPI | `SPI:SCLK CHAN1\|CHAN2` (default CHAN2), `SPI:MODE` 0–3, `SPI:BITS` 4–16, `SPI:BITO`, `SPI:WORD PAUS\|MAN`, `SPI:PAUS` (10 µs), `SPI:POIN` |
| LIN | `LIN:BAUD` (19200), `LIN:CHEC CLAS\|ENH`, `LIN:SOUR`, `LIN:LENG <id>,<bytes>` |
| CAN | `CAN:SOUR CHAN1\|CHAN2\|DIFF`, `CAN:BITR` 5k–1M (500k), `CAN:SAMP` %, `CAN:FD:BITR` (2M), `CAN:FD:SAMP`, `CAN:THR` (0.7 V) |
| All | `THR:CHAN1` / `THR:CHAN2` at the probe tip (default 1.65 V), `HYST:MODE AUTO\|MAN`, `HYST <V>` (0.2) |

Notes: DMX512 is fixed at 250k 8N2. RS-422 decodes as RS485. WS2812 needs ≥ 20 MS/s. IR needs the receiver
module's output at ≥ 10 kS/s. MDIO puts MDC on `UART:SOUR` and MDIO on the other channel.

## Signal generator (either profile)

| Command | Notes |
| --- | --- |
| `SOUR:FUNC SIN\|SQU\|TRI\|HALF\|POS\|RAMP\|ARB` ✓ | Waveform. |
| `SOUR:FREQ <f>` ✓ | ZT706S maximum: sine 10 MHz; square, triangle, half and positive sine 2 MHz; ramp 200 kHz. |
| `SOUR:VOLT <V>` ✓ | ZT706S amplitude, 0.1 V steps; ✓ default 3 V. |
| `SOUR:PULS:DCYC <%>` ✓ | Duty, 1–100 %. **Only while SQU is selected**; otherwise `-222`. |
| `OUTP ON\|OFF`, `OUTP?` ✓ | Output. |
| `OUTP:STAR OFF\|REST` | Output state at power-on. |
| `SOUR:ARB:DATA #<block>` ✓ | int16 LE codes 0–4095, 20–255 points on ZT706S (played as 8-bit). |
| `SOUR:ARB:DATA?`, `SOUR:ARB:POIN?`, `SOUR:ARB:SOUR?` | Read back, point count, source (NONE, FILE, REM). |
| `SOUR:ARB:SRAT <S/s>` | Sample rate. With ARB, `SOUR:FREQ` sets the repetition rate. ZT706S ARB output is untested by the firmware author. |

- `SYST:SET "generator.reference_output",OFF` disables the 1 kHz probe-compensation square that drives the output
  jack on the scope screen while the generator is OFF.
- While the generator streams from the DAC, the scope's maximum sample rate halves (`ADC max /2`).

## Bode / frequency response analyzer (scope screen)

- `BODE:ACT OPEN|RUN|STOP|SETUP|PLOT|RESULTS|SAVECSV|EXIT`.
- `BODE:CONT? <row>` / `BODE:CONT <row>,<index>` only work while the panel is open and no sweep is running.
- ✓ Every row is a choice list; read the choices with `BODE:CONT:OPT? <row>`.

  | Row | Choices |
  | --- | --- |
  | `START`, `STOP` | 1 Hz … 10 MHz in 1-2-5 steps |
  | `DENSITY` | 5, 10, 20, 50 points per decade |
  | `SETTLE` | e.g. 50 ms |
  | `AVERAGES` | 1, 3, 10 |
  | `DRIVE` | Shows the GEN amplitude |

- `BODE:STAT?` ✓ `state,points,measured,sweep`. States: IDLE, RUN, DONE, STOPPED, FAILED.
- `BODE:DATA?`: the status line, then rows of `freq f32, gain_dB f32, phase_deg f32, flags u32` (16 bytes each).
  Gain is valid when `flags & 0x3F7 == 0`; phase also needs `flags & 0x08 == 0`.
- Wiring: generator → DUT input AND CH1; DUT output → CH2.

## Files (`/openosc/<FOLDER>`)

- Folders: `SCREENSHOTS` (PNG), `LOGS` (DMM CSV logs), `CAPTURES` (`CAPnnnnn.CSV.GZ` / `.RAW.GZ`), `DECODE`, `FRA`
  (Bode CSV).
- `MMEM:CAT? "FOLDER"[,start]` ✓ returns `total,count,"name",size,...`.
- `MMEM:DATA? "FOLDER/NAME"` returns a block.
- `MMEM:DEL "FOLDER/NAME"`: check `SYST:ERR?` afterwards.

## Menu rows (`<menu>:CONT? row` / `:CONT:OPT? row[,start]` / `:CONT row,value`)

✓ A choice row replies `index,"name"`; a numeric row replies a number; `ACTION` rows run when written.

| Menu | Rows |
| --- | --- |
| `DISP` (Display) | `VIEW` (Y-T, X-Y, FFT, Y-T+FFT), `TRACESTYLE`, `GRID`, `GRIDBRIGHTNESS`, `SQUAREGRID`, `PERSISTENCE`, `AVERAGE`, `PEAKHOLD`, `GLOW`, `ZOOM`, `PAN`, `CENTERTRIGGER`, `CLEAR`, `CURSORCHANNEL`, `TIMECURSORS`, `VOLTAGECURSORS`, `CURSORAX`, `CURSORBX`, `CURSORAY`, `CURSORBY` (0–1000), `MATH` (Off, CH1+CH2, CH1-CH2), `MATHCOUPLING`, `REDUCTION` (Peak, HD mean, Auto), `INTERPOLATION`, the `FFT*` rows above, `COUNTERSOURCE`, `COUNTERAVERAGE`, `COUNTERPPM`, `COUNTERESTIMATE`, `COUNTERTIMED`, `COUNTERDECIMALS`, `VISIBLE1/2`, `INVERT1/2`, `GAIN1/2`, `POSITION1/2`, `REFERENCE1/2` |
| `CHAN1`, `CHAN2` | `ENABLED`, `COUPLING`, `PROBE`, `SCALE`, `INVERT`, `BRIGHTNESS`, `DENSITY`, `DENSITYCOLOR` |
| `ACQ` | `TIMEBASE`, `MEMORY`, `CAPTURED`, `RATE`, `ROLLING`, `DEEPMEMORY` |
| `MEAS` | `BASIS` (Screen or Record), `SHORTWINDOW` (frequency from the counter) |
| `SYST:DMM` | `RANGE`, `DISPLAY`, `COLORS`, `DIGITS`, `STATISTICS`, `BARGRAPH`, `BARUNIT`, `RELATIVE`, `RESETSTATISTICS`, `LOGGING`, `THERMOCOUPLE`, `JUNCTION`, `COLDJUNCTION`, `TEMPUNIT`, `SERIAL` |
| `SYST:DMM` (logging) | `LOGSTART`, `LOGMODE`, `LOGINTERVAL`, `LOGDURATION`, `LOGTHRESHOLD`, `LOGESTIMATE`. On-device logging to `/openosc/LOGS`. |
| `SYST:DMM` (warning) | `WARNING`, `WARNDC`, `WARNAC`, `WARNCOLOR` |
| `BODE` | Rows listed in the Bode section. |
| Appearance | `ANAL:LAY`, `SOUR:LAY`, `SYST:DMM:LAY`, `ANAL:COL` (layout and colors) |

## Settings paths (`SYST:SET`), with default values from the test unit

| Path | Value |
| --- | --- |
| `display.language` | "en" |
| `display.brightness` | 65 |
| `display.show_fps` | true |
| `display.show_sample_rate` | false |
| `display.battery` | "percent" |
| `display.clock_indicator` | false |
| `display.pan_moves_waveform` | false |
| `display.menu_left_step` | false |
| `display.swap_channels` | false |
| `display.scope_adjustment_popups` | false |
| `display.dmm_adjustment_popups` | false |
| `display.tooltips_off` | 0 |
| `display.menu_contrast` | "theme" |
| `display.backlight_timeout_s` | 0 |
| `display.backlight_idle_percent` | 0 |
| `scope.keys.auto` | "quick" |
| `scope.keys.keep_offset` | false |
| `scope.keys.f2_hold` | "home_view" |
| `scope.keys.f4_hold` | "cursor_settings" |
| `scope.keys.keep_zoom` | false |
| `scope.keys.invert_scale` | false |
| `scope.run_mode` | 0 |
| `scope.interleave_mode` | 2 |
| `scope.record_points` | 65536 |
| `multimeter.large_reading` | true |
| `multimeter.remember_function` | false |
| `usb.controller` | "enabled" |
| `power_off_minutes` | 0 |
| `power.wake` | "off" |
| `hold_ms` | 2000 |
| `generator.startup_output` | "off" |
| `generator.reference_output` | true |
| `power.battery_gain_permille` | 0 |
| `power.battery_offset_mv` | 0 |

`SYST:SET:KEYS? "<path>"` lists the allowed choices for a setting.

## Wireless notes

- Wi-Fi SCPI (TCP 5025), WebSocket (`ws://<ip>:5026/scpi`) and BLE share one wireless SCPI session, and an open USB
  serial session takes priority.
- The module's web admin at `http://openosc.local/` has Wi-Fi, Services (SCPI, BLE, idle sleep, time sync), a file
  manager, and the built-in **OpenOSC Panel** browser UI.
- Wireless transfers are slower than USB, so keep `WAV:POIN` modest.

# Hardware setup: OpenOSC and the ESP32-C3 Wireless Module on a ZT706S

These are the notes from setting up a ZT706S (board rev V2.7). The authoritative instructions are the OpenOSC
wiki's [Installation](https://github.com/bve/OpenOSC/wiki/Installation) and
[Wireless Module](https://github.com/bve/OpenOSC/wiki/Mod-ESP32-C3-Wireless-Module) pages. Read them first.

## 1. Install OpenOSC

1. Download `OpenOSC-Recovery-<model>-vX.ZTK` and `OpenOSC-Firmware-<model>-vX.OSC` from the
   [releases](https://github.com/bve/OpenOSC/releases) and check them against `SHA256SUMS`.
2. Hold **F1** while powering on to get "USB: Disk Driver" mode, and connect USB. **Use a data cable**: a
   charge-only cable shows nothing.
3. Copy the `.ZTK` into `firmware/` on the `FLASH` drive. The meter installs Recovery and reboots into it.
4. In Recovery, run **BACKUP FACTORY BOOT** and copy `/openosc/BACKUP/` to your computer.
5. Copy the `.OSC` into `/openosc/UPDATE/` and run **UPDATE FIRMWARE**.
6. On macOS, delete any `._*` AppleDouble files Finder or `cp` leaves on the FAT drive.

Rollback: flash the stock `.ZTK` the same way. The factory bootloader and calibration are never touched. Hold
**F2** at power-on to enter Recovery.

## 2. Flash the ESP32-C3 Super Mini

Hold BOOT while plugging the C3 into USB, then:

```bash
python3 -m pip install "esptool>=5,<6"
python3 -m esptool --chip esp32c3 --port /dev/cu.usbmodemXXXX --before no-reset \
  write-flash 0x0 esp32c3-addon-vX.bin
```

The image comes from `OpenOSC-ESP32-C3-vX.zip` in the same release.

## 3. Wire it in (ZT706S)

The ZT706S board has a 4-hole header on its right edge, below the "V2.7" silkscreen. It is labelled **TMS / TCK /
VIN / GND**.

| Header | ESP32-C3 Super Mini |
| --- | --- |
| TMS (SWDIO, PA13) | GPIO3 |
| TCK (SWCLK, PA14) | GPIO4 |
| VIN | **5V pin** |
| GND | GND |

- **VIN is the raw battery voltage (up to 4.2 V), not 3.3 V.** Feed it to the C3's 5V pin so the onboard regulator
  makes 3.3 V. The 3V3 pin is limited to 3.6 V. This differs from the ZT703S, whose pad is labelled VDD.
- Check which hole is GND before soldering, from the hole labels or with a continuity beep to the battery's
  negative terminal. Reversed power damages the C3 and the meter's debug pins.
- Insulate the C3 with tape and keep its antenna away from the metal shield can.
- Never plug USB into the C3 while it is wired to the meter.
- VIN stays live when the meter is off. If battery drain bothers you, add a switch.

## 4. Join your Wi-Fi

1. On the meter, hold **MENU** → **Wireless Module** → **Power** → **Wi-Fi mode** → **Access point**.
2. Join `OpenOSC-xxxxxx` (password `12345678`) from a phone or laptop and open `http://192.168.4.1/`.
3. In the **Wi-Fi** tab, choose **Join a network** and enter your 2.4 GHz network's name and password. Change the
   AP password.
4. In the **Services** tab, enable **Wi-Fi SCPI**.
5. On the meter, go to **Wireless Module** → **Station**. It shows its IP. `openosc.local` also works through mDNS.

Test it:

```bash
python3 skills/openosc/openosc.py --host <ip> info
```

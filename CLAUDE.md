# openosc-claude-skill: notes for working on this repo

A Claude Code skill (and plugin) that drives ZOYI ZT706S/ZT703S meters running OpenOSC over SCPI.

## Layout

| Path | What it is |
| --- | --- |
| `skills/openosc/SKILL.md` | What Claude reads when the skill triggers: safety, commands, playbook. Keep it under ~250 lines; put detail in `reference.md`. |
| `skills/openosc/openosc.py` | The CLI. **Standard library only**; it must run on macOS's `/usr/bin/python3` (3.9). No f-string backslashes, no `match`, no third-party imports. |
| `skills/openosc/reference.md` | Condensed OpenOSC SCPI reference. Mark formats verified on hardware with ✓. |
| `docs/hardware-setup.md` | Firmware and Wireless Module install notes. |
| `.claude-plugin/` | Plugin and marketplace manifests. |
| `install.sh` | Symlinks the skill into `~/.claude/skills/openosc`. |

## Conventions

- Send one SCPI command per write. Compound `;:` messages misbehaved over Wi-Fi.
- After setting commands, call `inst.cmd()`. It drains `SYST:ERR?` and raises on errors, so failures are never
  silent.
- DMM vs scope profile: call `inst.ensure("dmm"|"scope")` before profile-specific commands.
- Never add commands that run calibration, Recovery, firmware upload or deletion without an explicit flag the
  user must pass.
- Plots are drawn by the built-in PNG writer and 5×7 font. Add glyphs to `_FONT` if labels need new characters.

## Testing

There's no mock yet, so test against a real meter:

```bash
python3 -m py_compile skills/openosc/openosc.py      # also run with /usr/bin/python3
O="python3 skills/openosc/openosc.py"
$O info; $O dmm vdc; $O scope-status; $O scope-capture -p 1000 --no-save; $O gen; $O errors
```

Put the meter back as you found it (generator output OFF, view Y-T, decoder off, trigger sweep AUTO).

Upstream docs to re-check when OpenOSC updates: the wiki pages `SCPI-Reference` and `USB-and-Remote-Mode`, and
`docs/SCPI_DESKTOP.md`, `docs/SCOPE_TRIGGERS.md` and `docs/AWG.md` in bve/OpenOSC.

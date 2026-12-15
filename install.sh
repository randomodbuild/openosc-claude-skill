#!/bin/sh
# Install the openosc skill for Claude Code by symlinking it into ~/.claude/skills.
set -e
SRC="$(cd "$(dirname "$0")" && pwd)/skills/openosc"
DEST="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}/openosc"
mkdir -p "$(dirname "$DEST")"
if [ -e "$DEST" ] && [ ! -L "$DEST" ]; then
  BACKUP="$DEST.backup-$(date +%Y%m%d%H%M%S)"
  echo "Existing $DEST moved to $BACKUP"
  mv "$DEST" "$BACKUP"
fi
ln -sfn "$SRC" "$DEST"
chmod +x "$SRC/openosc.py"
echo "Installed: $DEST -> $SRC"
echo "Test it:   python3 $DEST/openosc.py info   (set OPENOSC_HOST or pass --host if openosc.local doesn't resolve)"

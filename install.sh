#!/usr/bin/env bash
#
# Install the `default-plus-speaker-sink` user service.
#
# Drops the Python script into ~/.local/bin/, the systemd unit into
# ~/.config/systemd/user/, then enables and starts the service.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
BIN_NAME=default-plus-speaker-sink
SERVICE_NAME=default-plus-speaker-sink.service

BIN_DEST="$HOME/.local/bin"
UNIT_DEST="$HOME/.config/systemd/user"

require() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "ERROR: '$1' not found in PATH. $2" >&2
        exit 1
    }
}

require pw-loopback "Install the 'pipewire' package."
require pw-dump    "Install the 'pipewire' package."
require pw-metadata "Install the 'pipewire' package."
require pw-mon     "Install the 'pipewire' package."
require wpctl      "Install the 'wireplumber' package."
require python3    "Install python3 >= 3.10."
require systemctl  "systemd is required."

mkdir -p "$BIN_DEST" "$UNIT_DEST"
install -m 755 "$SCRIPT_DIR/bin/$BIN_NAME"      "$BIN_DEST/"
install -m 644 "$SCRIPT_DIR/systemd/$SERVICE_NAME" "$UNIT_DEST/"

systemctl --user daemon-reload
systemctl --user enable --now "$SERVICE_NAME"

echo
echo "Installed $BIN_NAME and enabled $SERVICE_NAME."
echo
systemctl --user --no-pager status "$SERVICE_NAME" | head -10 || true
echo
echo "The virtual sink 'Default + Speaker' is now available."
echo "Route apps to it via 'pavucontrol' > Playback tab."

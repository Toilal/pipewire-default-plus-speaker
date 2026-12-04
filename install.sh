#!/usr/bin/env bash
#
# Install the `default-plus-speaker-sink` user service.
#
# Installs the package as a uv tool (isolated environment, CLI script
# in uv's tool bin directory, usually ~/.local/bin/), then enables the
# systemd user unit pointing at that script.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
SERVICE_NAME=default-plus-speaker-sink.service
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
require uv         "Install uv (https://docs.astral.sh/uv/getting-started/installation/)."
require systemctl  "systemd is required."

cd "$SCRIPT_DIR"

echo "Installing with uv..."
# --reinstall rebuilds from the working tree even when the version is
# unchanged; --force takes over an executable left by a previous
# pip-based install.
uv tool install --reinstall --force "$SCRIPT_DIR"
BIN_DIR="$(uv tool dir --bin)"

mkdir -p "$UNIT_DEST"
sed "s|^ExecStart=.*|ExecStart=$BIN_DIR/default-plus-speaker-sink|" \
    "$SCRIPT_DIR/systemd/$SERVICE_NAME" > "$UNIT_DEST/$SERVICE_NAME"
chmod 644 "$UNIT_DEST/$SERVICE_NAME"

systemctl --user daemon-reload
systemctl --user enable "$SERVICE_NAME"
systemctl --user restart "$SERVICE_NAME"

echo
echo "Installed default-plus-speaker-sink and enabled $SERVICE_NAME."
echo
systemctl --user --no-pager status "$SERVICE_NAME" | head -10 || true
echo
echo "The virtual sink 'Default + Speaker' is now available."
echo "Route apps to it via 'pavucontrol' > Playback tab."

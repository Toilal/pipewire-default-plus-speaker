#!/usr/bin/env bash
#
# Install the `default-plus-speaker-sink` user service.
#
# Builds the Python wheel via Poetry, installs it into the user
# site (which drops the CLI script at ~/.local/bin/), then enables
# the systemd user unit.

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
require python3    "Install python3 >= 3.10."
require pip        "Install python3-pip."
require poetry     "Install Poetry (https://python-poetry.org/docs/#installation)."
require systemctl  "systemd is required."

cd "$SCRIPT_DIR"

echo "Building wheel..."
rm -rf dist/
poetry build -f wheel

echo "Installing into user site..."
# --force-reinstall handles upgrades cleanly; --no-deps because we
# have no runtime deps (stdlib only) and we don't want pip resolving
# anything system-wide.
pip install --user --force-reinstall --no-deps dist/*.whl

mkdir -p "$UNIT_DEST"
install -m 644 "$SCRIPT_DIR/systemd/$SERVICE_NAME" "$UNIT_DEST/"

systemctl --user daemon-reload
systemctl --user enable --now "$SERVICE_NAME"

echo
echo "Installed default-plus-speaker-sink and enabled $SERVICE_NAME."
echo
systemctl --user --no-pager status "$SERVICE_NAME" | head -10 || true
echo
echo "The virtual sink 'Default + Speaker' is now available."
echo "Route apps to it via 'pavucontrol' > Playback tab."

#!/usr/bin/env bash
#
# Uninstall the `default-plus-speaker-sink` user service.

set -euo pipefail

BIN_NAME=default-plus-speaker-sink
SERVICE_NAME=default-plus-speaker-sink.service

systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/$SERVICE_NAME"
rm -f "$HOME/.local/bin/$BIN_NAME"
systemctl --user daemon-reload

echo "Uninstalled $BIN_NAME and $SERVICE_NAME."

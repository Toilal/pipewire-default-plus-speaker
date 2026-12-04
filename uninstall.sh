#!/usr/bin/env bash
#
# Uninstall the `default-plus-speaker-sink` user service.

set -euo pipefail

SERVICE_NAME=default-plus-speaker-sink.service

systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/$SERVICE_NAME"
systemctl --user daemon-reload

uv tool uninstall pipewire-default-plus-speaker 2>/dev/null || true

echo "Uninstalled default-plus-speaker-sink and $SERVICE_NAME."

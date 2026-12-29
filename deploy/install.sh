#!/usr/bin/env bash
# Installs and starts the warden as a user service. Safe to run again after an update.
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --no-dev
install -Dm644 deploy/inference-warden.service "$HOME/.config/systemd/user/inference-warden.service"
systemctl --user daemon-reload
systemctl --user enable inference-warden
systemctl --user restart inference-warden
for _ in {1..20}; do
  if curl -sf http://127.0.0.1:8090/warden/status; then
    echo
    echo "Inference Warden is running."
    exit 0
  fi
  sleep 0.5
done
echo "Inference Warden did not start. See: journalctl --user -u inference-warden" >&2
exit 1

#!/usr/bin/env bash
set -euo pipefail

sudo apt-get update
sudo xargs -r -a packages.txt apt-get install --yes --no-install-recommends

python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sudo npm install --global @github/copilot

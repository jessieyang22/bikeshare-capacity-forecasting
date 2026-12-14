#!/bin/bash
# Wrapper for the launchd job that runs one Phase B poll every 300 seconds.
# It finds the repo from its own location, so no machine-specific path is stored here.
# /usr/bin/python3 is used because its certificate store works out of the box on macOS.
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/raw/logs
exec /usr/bin/python3 data/download_gbfs_snapshots.py --once

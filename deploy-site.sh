#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

make zip-full
scp site/index.html site/privacy.html tmp/decky-streamer.zip vps:/etc/nginx/sites/decky/

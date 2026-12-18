#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3.12 -m scripts.build_lambda

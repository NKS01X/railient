#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
# Build on the AWS-compatible runtime image for native wheel compatibility.
docker run --rm --platform linux/amd64 --entrypoint /bin/bash \
  -v "$PWD:/src:ro" -v "$PWD/build:/out" public.ecr.aws/sam/build-python3.12 \
  -c 'set -eu; mkdir -p /tmp/package; pip install -r /src/requirements.txt -t /tmp/package; cp -r /src/backend /src/data /tmp/package/; find /tmp/package -type d -name __pycache__ -prune -exec rm -rf {} +; cd /tmp/package; python -m zipfile -c /out/lambda.zip .'

#!/bin/sh
# Push the current build to a running controller over the network (same signed bundle
# the iOS app sends over Bluetooth).
#   tools/push.sh dmxpi.local
set -eu
HOST=${1:?usage: tools/push.sh host[:port]}
cd "$(dirname "$0")/.."
python3 tools/build.py
TGZ=$(ls dist/dmxpi-*.tgz)
SIG=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sig"])' "${TGZ%.tgz}.json")
curl -sS --max-time 120 -H 'Content-Type: application/octet-stream' -H "X-Dmxpi-Sig: $SIG" -H "X-Dmxpi-Token: ${DMXPI_TOKEN:-}" \
  --data-binary "@$TGZ" "http://$HOST/api/update"
echo

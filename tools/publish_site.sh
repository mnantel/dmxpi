#!/bin/sh
# Publishes site/ to the web server's document root (nginx serves /var/www/html).
#   tools/publish_site.sh user@host
set -eu
HOST=${1:?usage: tools/publish_site.sh user@host}
cd "$(dirname "$0")/../site"
tar -czf - index.html dmxpi | ssh "$HOST" 'set -e
  T=$(mktemp -d); tar -xzf - -C "$T"
  sudo mkdir -p /var/www/html/dmxpi
  sudo install -m 644 "$T/index.html" /var/www/html/index.html
  sudo install -m 644 "$T"/dmxpi/* /var/www/html/dmxpi/
  rm -rf "$T"; ls -l /var/www/html /var/www/html/dmxpi'

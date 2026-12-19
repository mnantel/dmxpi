#!/bin/sh
# Starts the current controller release. Deliberately tiny and never replaced by updates.
#
# After an update, data/pending exists until the new release has run healthily for a
# while (it then deletes the file itself). If the new release keeps dying before that,
# this script switches back to the previous release.
B=/opt/dmxpi
P=$B/data/pending
if [ -f "$P" ]; then
  tries=$(cat "$P" 2>/dev/null)
  case "$tries" in ''|*[!0-9]*) tries=0 ;; esac
  if [ "$tries" -ge 3 ] && [ -L "$B/previous" ]; then
    echo "dmxpi: update failed to start $tries times, rolling back to $(readlink "$B/previous")"
    ln -sfn "$(readlink "$B/previous")" "$B/current.new" && mv -T "$B/current.new" "$B/current"
    rm -f "$P"
  else
    echo $((tries + 1)) > "$P"
  fi
fi
cd "$B/current" || exit 1
exec "$B/venv/bin/python" -u -m dmxpi --base "$B"

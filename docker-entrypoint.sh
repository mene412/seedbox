#!/bin/sh
# Fix the ownership of the mounted data folder, then run the app without root privileges.
set -e
if [ "$(id -u)" = "0" ]; then
    mkdir -p /data/backups
    chown -R seedbox:seedbox /data
    exec setpriv --reuid=seedbox --regid=seedbox --init-groups "$@"
fi
exec "$@"

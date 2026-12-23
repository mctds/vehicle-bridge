#!/bin/sh
set -eu
umask 077
mkdir -p /data/vehicle_bridge
chown 10001:10001 /data/vehicle_bridge
chmod 0700 /data/vehicle_bridge
exec su -s /bin/sh bridge -c 'exec python /opt/vehicle-bridge/app/main.py --data /data/vehicle_bridge --ha'

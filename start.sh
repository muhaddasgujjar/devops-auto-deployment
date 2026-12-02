#!/bin/sh
# Refuses to start without GREETING so the platform's crash diagnosis and rollback can be tested.
if [ -z "$GREETING" ]; then
  echo "Error: Missing required environment variable GREETING" >&2
  exit 1
fi
echo "Starting release-lab sample on port ${PORT:-8080} (greeting: $GREETING)"
exec httpd -f -v -p "${PORT:-8080}" -h /www

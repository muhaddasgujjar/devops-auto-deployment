#!/bin/sh
# Refuses to start without GREETING so the platform's crash diagnosis and rollback can be tested.
if [ -z "$GREETING" ]; then
  echo "Error: Missing required environment variable GREETING" >&2
  exit 1
fi
# MODE=error makes /cgi-bin/check return HTTP 500; MODE=slow makes it take 2 seconds. Health checks stay green.
printf '%s' "${MODE:-ok}" > /tmp/mode
echo "Starting release-lab sample on port ${PORT:-8080} (greeting: $GREETING, mode: ${MODE:-ok})"
exec httpd -f -v -p "${PORT:-8080}" -h /www

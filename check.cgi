#!/bin/sh
mode=$(cat /tmp/mode 2>/dev/null)
if [ "$mode" = "error" ]; then
  printf 'Status: 500 Internal Server Error\r\nContent-Type: text/plain\r\n\r\nsimulated failure\n'
  exit 0
fi
if [ "$mode" = "slow" ]; then sleep 2; fi
printf 'Content-Type: text/plain\r\n\r\nok\n'

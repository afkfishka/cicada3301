#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .led-venv/bin/python ]; then
    printf '%s\n' 'First install the LED driver as described in README-LED.md'
    exit 1
fi
exec sudo .led-venv/bin/python raspberry/led_hardware.py "$@"

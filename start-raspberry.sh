#!/bin/sh
set -eu
cd "$(dirname "$0")"

db=raspberry/.data/single.sqlite3
if [ ! -f "$db" ]; then
    python3 raspberry/app.py verify
    python3 raspberry/app.py --db "$db" init
fi

exec python3 raspberry/app.py --db "$db" serve --host 0.0.0.0 --port 8081

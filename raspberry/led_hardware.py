"""Low-brightness WS281x output. Run separately from the web server."""

import argparse
import sys
import time
from pathlib import Path

from store import Problem, Store


COUNT = 72
BRIGHTNESS = 8
MAX_LIT = 4


def frame(mode, progress, elapsed):
    pixels = [(0, 0, 0)] * COUNT
    position = min(COUNT - 1, max(0, round(progress * (COUNT - 1))))
    color = (0, 100, 0)
    if mode == "wrong":
        if not (elapsed < .4 or .8 <= elapsed < 1.2):
            return pixels
        color = (180, 0, 0)
    elif mode in ("hint_ready", "hint"):
        color = (100, 70, 0)
    elif mode in ("accepted", "finished"):
        position = int(elapsed * 35) % COUNT
        color = (0, 160, 0)
    else:
        pixels[position] = color
        return pixels
    for offset in range(MAX_LIT):
        pixels[(position + offset) % COUNT] = color
    return pixels


def main():
    parser = argparse.ArgumentParser(description="CICADA3301 WS281x: 72 LEDs, GPIO21, low brightness")
    parser.add_argument("--db", type=Path, default=Path(__file__).parent / ".data/single.sqlite3")
    parser.add_argument("--test", action="store_true", help="brief RGB test of the first LED")
    args = parser.parse_args()
    from rpi_ws281x import PixelStrip, Color, ws

    strip = PixelStrip(COUNT, 21, freq_hz=800000, dma=10, invert=False,
                      brightness=BRIGHTNESS, channel=0, strip_type=ws.WS2811_STRIP_GRB)
    strip.begin()

    def show(pixels):
        for index, rgb in enumerate(pixels):
            strip.setPixelColor(index, Color(*rgb))
        strip.show()

    try:
        show([(0, 0, 0)] * COUNT)
        if args.test:
            for rgb in ((128, 0, 0), (0, 128, 0), (0, 0, 128)):
                pixels = [(0, 0, 0)] * COUNT
                pixels[0] = rgb
                show(pixels)
                time.sleep(.8)
            return
        if not args.db.is_file():
            raise Problem(404, "Сначала запустите занятие.")
        store = Store(args.db)
        team = store.kiosk_team()
        last_event = None
        initialized = False
        effect = None
        effect_start = 0
        print("LED: 72 WS281x, GPIO21, brightness 8/255, maximum 4 lit", flush=True)
        while True:
            with store.connect() as con:
                total = store.settings(con)["total"]
                row = con.execute("SELECT * FROM teams WHERE id=?", (team,)).fetchone()
                state = store.led_state(con, row, total, store.stage_details(con, team, total))
            event = state["event"]
            if initialized and event and event["id"] != last_event and event["age_ms"] < 4000:
                effect = "finished" if row["finished"] and event["kind"] == "accepted" else event["kind"]
                effect_start = time.monotonic()
            last_event = event["id"] if event else None
            initialized = True
            elapsed = time.monotonic() - effect_start
            mode = effect if effect and elapsed < 2 else state["mode"]
            show(frame(mode, state["progress"], elapsed))
            time.sleep(.04)
    finally:
        show([(0, 0, 0)] * COUNT)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f"LED error: {error}", file=sys.stderr)
        sys.exit(1)

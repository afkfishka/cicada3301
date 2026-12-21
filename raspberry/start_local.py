"""Start the Windows kiosk and open its verified address in the default browser."""

import argparse
import sys
import threading
import webbrowser
from urllib.request import ProxyHandler, build_opener

from app import ROOT, Station, verify_materials
from store import Problem, Store


def main():
    parser = argparse.ArgumentParser(description="Запуск локального терминала CICADA3301")
    parser.add_argument("--check", action="store_true", help="проверить запуск без открытия браузера")
    args = parser.parse_args()
    manifest = verify_materials()
    store = Store(ROOT / ".data" / "single.sqlite3")
    if not store.path.is_file():
        for label, code in store.initialize(archive=False):
            print(f"{label}: {code}")
    store.kiosk_team()

    outcome = []

    def check_and_open(url):
        try:
            local = build_opener(ProxyHandler({}))
            with local.open(url, timeout=4) as response:
                print(f"CICADA3301: HTTP {response.status} · {url}", flush=True)
            if not args.check:
                webbrowser.open(url)
        except OSError as error:
            outcome.append(error)
        finally:
            if args.check or outcome:
                server.shutdown()

    # Let the OS choose a free port, including when an earlier preview is still open.
    with Station(("127.0.0.1", 0), store, manifest) as server:
        url = f"http://127.0.0.1:{server.server_port}/kiosk"
        worker = threading.Thread(target=check_and_open, args=(url,), daemon=True)
        worker.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
        worker.join(timeout=5)
        if outcome:
            raise outcome[0]


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, Problem) as error:
        print(f"Ошибка запуска: {error}", file=sys.stderr)
        sys.exit(1)

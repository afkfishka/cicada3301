"""CICADA3301 local HTTP service and administration commands."""

import argparse
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import sqlite3
import sys
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from missions import MISSIONS, VARIANTS
from store import SESSION_AGE, Problem, Store


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
MATERIALS = ROOT / "materials"
MATERIAL_ROUTES = ("northern-lights", "reserve-beacon", "quartz-marker", "tidal-station", "zenith-antenna")
MATERIAL_STAGES = ("signal-intercept", "encoded-message", "embedded-note", "checksum", "local-archive")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/display": ("index.html", "text/html; charset=utf-8"),
    "/kiosk": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/ascii.js": ("ascii.js", "text/javascript; charset=utf-8"),
    "/led-preview.js": ("led-preview.js", "text/javascript; charset=utf-8"),
}
COOKIE = "cicada_session"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
ASSET = re.compile(r"/asset/([1-5])/([a-z0-9.-]{1,60})")
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{16,80}")


def material_path(variant, stage, name):
    route = MATERIALS / MATERIAL_ROUTES[variant - 1]
    if route.is_dir():
        return route / MATERIAL_STAGES[stage - 1] / name
    return MATERIALS / str(variant) / str(stage) / name


def verify_materials():
    manifest = json.loads((MATERIALS / "manifest.json").read_text(encoding="utf-8"))
    for variant, _ in enumerate(VARIANTS, start=1):
        for stage, mission in enumerate(MISSIONS, start=1):
            for name in mission["files"]:
                path = material_path(variant, stage, name)
                contents = path.read_bytes()
                expected = manifest[str(variant)][str(stage)][name]
                if expected != {"bytes": len(contents), "sha256": hashlib.sha256(contents).hexdigest()}:
                    raise ValueError(f"Контрольная сумма материала отличается: {variant}/{stage}/{name}")
    return manifest


class Station(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, address, store, manifest):
        self.store = store
        self.manifest = manifest
        self.connections = threading.BoundedSemaphore(32)
        self.login_lock = threading.Lock()
        self.login_attempts = {}
        super().__init__(address, Handler)

    def get_request(self):
        conn, peer = super().get_request()
        conn.settimeout(8)
        return conn, peer

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()

    def allow_login(self, ip):
        now = time.monotonic()
        with self.login_lock:
            self.login_attempts = {key: value for key, value in self.login_attempts.items() if value[0] > now}
            expiry, count = self.login_attempts.get(ip, (now + 60, 0))
            if count >= 12 or (ip not in self.login_attempts and len(self.login_attempts) >= 512):
                raise Problem(429, "Слишком много попыток входа. Повторите через минуту.")
            self.login_attempts[ip] = expiry, count + 1


class Handler(BaseHTTPRequestHandler):
    server_version = "CICADA3301"
    sys_version = ""

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 500:
            super().log_request(code, size)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        try:
            self.check_host()
            path = self.path.partition("?")[0]
            if self.command == "GET":
                self.handle_get(path)
            else:
                self.handle_post(path, self.read_json())
        except Problem as error:
            self.send_json({"error": str(error)}, error.status)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except sqlite3.OperationalError as error:
            self.log_error("SQLite: %s", error)
            self.send_json({"error": "Хранилище временно недоступно. Повторите запрос."}, 503)

    def check_host(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            raise Problem(400, "Укажите адрес стенда.")
        raw_host = hosts[0]
        host, separator, port = raw_host.partition(":")
        if (not separator and self.server.server_port != 80) or (separator and port != str(self.server.server_port)):
            raise Problem(400, "Используйте фактический HTTP-порт стенда.")
        if host == "localhost" and self.client_address[0] == "127.0.0.1":
            return
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            raise Problem(400, "Откройте стенд по его локальному IPv4-адресу.") from None
        if ip.is_unspecified or ip.is_multicast:
            raise Problem(400, "Используйте IPv4-адрес сетевого интерфейса.")
        if self.server.server_address[0] not in ("0.0.0.0", host):
            raise Problem(400, "Этот адрес не настроен для стенда.")

    def token(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        if cookie is not None and TOKEN.fullmatch(cookie.value):
            return cookie.value
        return ""

    def read_json(self):
        origin = self.headers.get("Origin")
        cross_origin = self.headers.get("Sec-Fetch-Site") == "cross-site" or (
            origin is not None and origin != "http://" + self.headers["Host"]
        )
        sizes = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") is not None or len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,4}", sizes[0]):
            raise Problem(400, "Некорректная длина запроса.")
        size = int(sizes[0])
        if not 1 <= size <= 4096:
            raise Problem(413, "Запрос слишком длинный.")
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "Ожидается запрос в формате JSON.")
        payload = self.rfile.read(size)
        if cross_origin:
            raise Problem(403, "Отправьте запрос со страницы стенда.")
        try:
            data = json.loads(payload)
        except (UnicodeError, ValueError, RecursionError):
            raise Problem(400, "Некорректный JSON.") from None
        if not isinstance(data, dict):
            raise Problem(400, "Ожидается объект JSON.")
        return data

    def send_data(self, data, mime, status=200, **headers):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200, **headers):
        self.send_data(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8",
                       status, **headers)

    def kiosk_access(self):
        if self.client_address[0] != "127.0.0.1":
            raise Problem(403, "Сенсорный терминал доступен на самом стенде.")
        return self.server.store.kiosk_team()

    def handle_get(self, path):
        if path == "/kiosk":
            self.kiosk_access()
        if path == "/kiosk/api/state":
            team = self.kiosk_access()
            self.send_json(self.server.store.state("team", team, self.server.manifest))
            return
        if path in STATIC:
            filename, mime = STATIC[path]
            self.send_data((WEB / filename).read_bytes(), mime)
            return
        store = self.server.store
        role, team = store.identity(self.token())
        if path == "/api/state":
            self.send_json(store.state(role, team, self.server.manifest))
        elif path == "/api/display":
            if role != "teacher" and self.client_address[0] != "127.0.0.1":
                raise Problem(403, "Экран доступен на стенде и преподавателю.")
            self.send_json(store.display())
        elif path == "/api/export" and role == "teacher":
            self.send_data(store.export(), "text/csv; charset=utf-8",
                           Content_Disposition='attachment; filename="cicada-session.csv"')
        elif role == "team" and (match := ASSET.fullmatch(path)):
            stage, name = int(match[1]), match[2]
            if name not in MISSIONS[stage - 1]["files"]:
                raise Problem(404, "Материал недоступен.")
            variant = store.file_variant(team, stage)
            asset = material_path(variant, stage, name)
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            self.send_data(asset.read_bytes(), mime, Content_Disposition=f'attachment; filename="{name}"')
        else:
            raise Problem(404, "Страница или материал недоступны.")

    def handle_post(self, path, data):
        store = self.server.store
        token = self.token()
        if path == "/api/login":
            self.server.allow_login(self.client_address[0])
            token = store.login(data.get("code"), token)
            if token is None:
                raise Problem(401, "Код не распознан. Проверьте код, выданный преподавателем.")
            self.send_json({"ok": True},
                           Set_Cookie=f"{COOKIE}={token}; Path=/; Max-Age={SESSION_AGE}; HttpOnly; SameSite=Strict")
            return
        if path == "/api/logout":
            store.logout(token)
            self.send_json({"ok": True}, Set_Cookie=f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
            return
        if path in ("/kiosk/api/answer", "/kiosk/api/hint"):
            role, team = "team", self.kiosk_access()
            path = path.removeprefix("/kiosk")
        else:
            role, team = store.identity(token)
        if path in ("/api/answer", "/api/hint") and role == "team":
            revision = data.get("revision")
            if type(revision) is not int or not 0 <= revision <= 2**53 - 1:
                raise Problem(400, "Версия этапа указана неверно.")
            if path == "/api/hint":
                store.show_hint(team, revision)
                self.send_json({"ok": True})
                return
            qid, answer = data.get("qid"), data.get("answer")
            if not isinstance(qid, str) or not REQUEST_ID.fullmatch(qid):
                raise Problem(400, "Некорректный идентификатор отправки.")
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 160:
                raise Problem(400, "Введите ответ длиной от 1 до 160 символов.")
            self.send_json(store.answer(team, qid, revision, answer))
        elif path == "/api/select" and role == "teacher":
            selected = data.get("team_id")
            if "team_id" not in data or (selected is not None and (type(selected) is not int or not 1 <= selected <= len(VARIANTS))):
                raise Problem(400, "Выберите команду.")
            store.select(selected)
            self.send_json({"ok": True})
        elif path == "/api/evidence" and role == "teacher":
            selected, stage, confirmed = data.get("team_id"), data.get("stage"), data.get("confirmed")
            if (type(selected) is not int or not 1 <= selected <= len(VARIANTS)
                    or type(stage) is not int or not 1 <= stage <= len(MISSIONS) or type(confirmed) is not bool):
                raise Problem(400, "Укажите команду, этап и отметку преподавателя.")
            store.mark_evidence(selected, stage, confirmed)
            self.send_json({"ok": True})
        else:
            raise Problem(403, "Для этого действия требуется соответствующий код доступа.")


def main():
    parser = argparse.ArgumentParser(description="Локальный учебный стенд CICADA3301")
    parser.add_argument("--db", type=Path, default=ROOT / ".data" / "session.sqlite3", help="файл базы занятия")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="создать занятие и напечатать коды доступа")
    init.add_argument("--archive", action="store_true", help="открыть пятый этап в этом занятии")
    commands.add_parser("codes", help="обновить коды и завершить текущие сеансы")
    commands.add_parser("verify", help="проверить манифест цифровых материалов")
    serve = commands.add_parser("serve", help="запустить локальный HTTP-сервис")
    serve.add_argument("--host", type=ipaddress.IPv4Address, default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()
    os.umask(0o077)
    store = Store(args.db)
    try:
        if args.command == "verify":
            manifest = verify_materials()
            count = sum(len(files) for stages in manifest.values() for files in stages.values())
            print(f"Манифест проверен: {count} файлов.")
            return
        if args.command == "init":
            codes = store.initialize(args.archive)
        else:
            if not args.db.is_file():
                parser.error("База занятия не найдена. Сначала выполните init.")
            if args.command == "codes":
                codes = store.rotate_codes()
            else:
                if not 1 <= args.port <= 65535:
                    parser.error("Порт должен быть от 1 до 65535.")
                manifest = verify_materials()
                with store.connect() as con:
                    if store.settings(con) is None:
                        parser.error("Занятие не настроено. Выполните init.")
                with Station((str(args.host), args.port), store, manifest) as server:
                    print(f"CICADA3301: http://{args.host}:{args.port}/", flush=True)
                    server.serve_forever()
                return
        for label, code in codes:
            print(f"{label}: {code}")
    except KeyboardInterrupt:
        return
    except (OSError, sqlite3.Error, ValueError, Problem, KeyError) as error:
        print(f"Ошибка запуска: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()

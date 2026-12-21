"""SQLite state for the team routes, sessions and display."""

import csv
import hashlib
import io
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from missions import MISSIONS, VARIANTS


SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    variant INTEGER NOT NULL UNIQUE,
    stage INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    started INTEGER,
    finished INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    total INTEGER NOT NULL CHECK(total IN (4, 5)),
    selected INTEGER REFERENCES teams(id)
);
CREATE TABLE IF NOT EXISTS credentials (
    id INTEGER PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    team INTEGER REFERENCES teams(id)
);
CREATE TABLE IF NOT EXISTS sessions (
    digest TEXT PRIMARY KEY,
    credential INTEGER NOT NULL REFERENCES credentials(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stages (
    team INTEGER NOT NULL REFERENCES teams(id),
    number INTEGER NOT NULL,
    wrong INTEGER NOT NULL DEFAULT 0,
    hint INTEGER NOT NULL DEFAULT 0,
    evidence INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (team, number)
);
CREATE TABLE IF NOT EXISTS attempts (
    team INTEGER NOT NULL REFERENCES teams(id),
    qid TEXT NOT NULL,
    stage INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    status TEXT NOT NULL,
    received INTEGER NOT NULL,
    PRIMARY KEY (team, qid)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team INTEGER NOT NULL REFERENCES teams(id),
    stage INTEGER NOT NULL,
    kind TEXT NOT NULL,
    occurred INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_team ON events(team, id);
"""

SESSION_AGE = 8 * 60 * 60
CODE = re.compile(r"(?:[0-9]{6}|[A-Za-z0-9_-]{24})")


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def iso_time(seconds):
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Store:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self, write=False):
        con = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with con:
                yield con
        finally:
            con.close()

    def initialize(self, archive, team_count=1):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # executescript starts its own transaction before application state is written.
        with closing(sqlite3.connect(self.path)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
        with self.connect(write=True) as con:
            if con.execute("SELECT id FROM settings").fetchone():
                raise Problem(409, "Занятие уже создано. Команда codes обновляет коды существующего занятия.")
            con.execute("INSERT INTO settings (id, total) VALUES (1, ?)", (5 if archive else 4,))
            con.executemany("INSERT INTO teams (id, name, variant) VALUES (?, ?, ?)", (
                (number, f"Команда {number:02}", number) for number in range(1, team_count + 1)
            ))
            return self.new_codes(con)

    def kiosk_team(self):
        with self.connect() as con:
            teams = con.execute("SELECT id FROM teams LIMIT 2").fetchall()
        if len(teams) != 1:
            raise Problem(409, "Для сенсорного терминала нужно занятие с одной командой.")
        return teams[0]["id"]

    def new_codes(self, con):
        con.execute("DELETE FROM credentials")
        labels = [("Преподаватель", None)]
        labels.extend((row["name"], row["id"]) for row in con.execute("SELECT id, name FROM teams ORDER BY id"))
        team_codes = iter(secrets.SystemRandom().sample(range(1_000_000), len(labels) - 1))
        codes = []
        for label, team in labels:
            code = secrets.token_urlsafe(18) if team is None else f"{next(team_codes):06d}"
            con.execute("INSERT INTO credentials (digest, team) VALUES (?, ?)", (digest(code), team))
            codes.append((label, code))
        return codes

    def rotate_codes(self):
        with self.connect(write=True) as con:
            return self.new_codes(con)

    def login(self, code, prior_token):
        if not isinstance(code, str) or len(code) > 80 or not CODE.fullmatch(code.strip()):
            return None
        with self.connect(write=True) as con:
            credential = con.execute("SELECT id FROM credentials WHERE digest=?", (digest(code.strip()),)).fetchone()
            if credential is None:
                return None
            now = int(time.time())
            con.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            con.execute("DELETE FROM sessions WHERE digest=?", (digest(prior_token),))
            token = secrets.token_urlsafe(32)
            con.execute("INSERT INTO sessions VALUES (?, ?, ?)", (digest(token), credential["id"], now + SESSION_AGE))
            return token

    def logout(self, token):
        with self.connect(write=True) as con:
            con.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))

    def identity(self, token):
        if not token:
            return "guest", None
        with self.connect() as con:
            row = con.execute("""
                SELECT credentials.team FROM sessions JOIN credentials ON credentials.id = sessions.credential
                WHERE sessions.digest=? AND sessions.expires>?
            """, (digest(token), int(time.time()))).fetchone()
        if row is None:
            return "guest", None
        return ("teacher", None) if row["team"] is None else ("team", row["team"])

    def settings(self, con):
        return con.execute("SELECT total, selected FROM settings WHERE id=1").fetchone()

    def stage_details(self, con, team, total):
        rows = {row["number"]: row for row in con.execute("SELECT * FROM stages WHERE team=?", (team,))}
        return [
            {"number": number, "wrong": rows[number]["wrong"], "hint": bool(rows[number]["hint"]),
             "evidence": bool(rows[number]["evidence"])}
            if number in rows else {"number": number, "wrong": 0, "hint": False, "evidence": False}
            for number in range(1, total + 1)
        ]

    def team(self, row, total, stages):
        passed = row["stage"] - 1
        checked = sum(item["evidence"] for item in stages[:4])
        archive_point = total == 5 and passed == 5 and stages[4]["evidence"]
        return {
            "id": row["id"], "name": row["name"], "variant": row["variant"],
            "title": VARIANTS[row["variant"] - 1][0], "stage": row["stage"], "revision": row["revision"],
            "errors": row["errors"], "started": iso_time(row["started"]), "finished": row["finished"] is not None,
            "total": total, "score": min(passed, 4) + checked + int(archive_point), "checked": checked,
        }

    def events(self, con, team, limit):
        return [
            {"id": row["id"], "kind": row["kind"], "stage": row["stage"], "time": iso_time(row["occurred"])}
            for row in con.execute("SELECT * FROM events WHERE team=? ORDER BY id DESC LIMIT ?", (team, limit))
        ]

    def routes(self, total):
        return [{"number": number, "title": mission["title"]}
                for number, mission in enumerate(MISSIONS[:total], start=1)]

    def led_state(self, con, row, total, stages):
        stage = row["stage"]
        hint_ready = stage <= total and stages[stage - 1]["wrong"] >= 2 and not stages[stage - 1]["hint"]
        latest = con.execute("SELECT id, kind, occurred FROM events WHERE team=? ORDER BY id DESC LIMIT 1",
                             (row["id"],)).fetchone()
        event = {"id": latest["id"], "kind": latest["kind"],
                 "age_ms": max(0, int(time.time() * 1000) - latest["occurred"] * 1000)} if latest else None
        return {
            "team_id": row["id"], "hardware_enabled": False,
            "mode": "finished" if row["finished"] is not None else "hint_ready" if hint_ready else "idle",
            "progress": min(stage - 1, total) / total, "event": event,
        }

    def state(self, role, team_id, materials):
        with self.connect() as con:
            total, selected = self.settings(con)
            data = {"role": role, "routes": self.routes(total)}
            if role == "guest":
                return data
            if role == "teacher":
                teams = []
                led = None
                for row in con.execute("SELECT * FROM teams ORDER BY id"):
                    stages = self.stage_details(con, row["id"], total)
                    teams.append({**self.team(row, total, stages), "stages": stages})
                    if row["id"] == selected:
                        led = self.led_state(con, row, total, stages)
                return {**data, "teams": teams, "selected": selected, "led": led}
            row = con.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone()
            stages = self.stage_details(con, team_id, total)
            stage = row["stage"]
            mission = None
            if stage <= total:
                spec = MISSIONS[stage - 1]
                details = stages[stage - 1]
                asset_names = materials[str(row["variant"])][str(stage)]
                mission = {key: spec[key] for key in ("title", "description", "input")}
                mission.update(
                    assets=[{"name": name, "url": f"/asset/{stage}/{name}", **asset_names[name]}
                            for name in spec["files"]],
                    reference_assets=[{"name": "welcome.jpg", "url": "/asset/3/welcome.jpg",
                                       **materials[str(row["variant"])]["3"]["welcome.jpg"]}]
                    if stage == 4 else [],
                    hint=spec["hint"] if details["hint"] else None,
                    hint_available=details["wrong"] >= 2,
                )
            return {**data, "team": self.team(row, total, stages), "mission": mission,
                    "events": self.events(con, team_id, 8), "led": self.led_state(con, row, total, stages)}

    def file_variant(self, team, stage):
        with self.connect() as con:
            row = con.execute("SELECT variant, stage FROM teams WHERE id=?", (team,)).fetchone()
            if row is not None and 1 <= stage <= min(row["stage"], self.settings(con)["total"]):
                return row["variant"]
        raise Problem(404, "Материал недоступен.")

    def answer(self, team, qid, revision, answer):
        with self.connect(write=True) as con:
            prior = con.execute("""
                SELECT status, stage + (status = 'accepted') AS stage, revision
                FROM attempts WHERE team=? AND qid=?
            """, (team, qid)).fetchone()
            if prior:
                return dict(prior)
            row = con.execute("SELECT * FROM teams WHERE id=?", (team,)).fetchone()
            total = self.settings(con)["total"]
            stage, latest = row["stage"], row["revision"]
            if revision != latest or stage > total:
                status = "stale" if revision != latest else "finished"
                return {"status": status, "stage": stage, "revision": latest}
            value = " ".join(answer.lower().split()) if stage == 4 else answer.strip()
            correct = value == VARIANTS[row["variant"] - 1][stage]
            next_stage = stage + int(correct)
            next_revision = latest + 1
            status = "accepted" if correct else "wrong"
            now = int(time.time())
            con.execute("""
                UPDATE teams SET stage=?, revision=?, errors=errors+?,
                started=COALESCE(started, ?), finished=? WHERE id=?
            """, (next_stage, next_revision, int(not correct), now, now if next_stage > total else None, team))
            if not correct:
                con.execute("""
                    INSERT INTO stages (team, number, wrong) VALUES (?, ?, 1)
                    ON CONFLICT(team, number) DO UPDATE SET wrong=wrong+1
                """, (team, stage))
            con.execute("INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?)",
                        (team, qid, stage, next_revision, status, now))
            con.execute("INSERT INTO events (team, stage, kind, occurred) VALUES (?, ?, ?, ?)",
                        (team, stage, status, now))
            return {"status": status, "stage": next_stage, "revision": next_revision}

    def show_hint(self, team, revision):
        with self.connect(write=True) as con:
            row = con.execute("SELECT stage, revision FROM teams WHERE id=?", (team,)).fetchone()
            if row["revision"] != revision:
                raise Problem(409, "Этап обновился. Загрузите его текущее состояние.")
            changed = con.execute("""
                UPDATE stages SET hint=1 WHERE team=? AND number=? AND wrong>=2 AND hint=0
            """, (team, row["stage"])).rowcount
            if changed:
                con.execute("INSERT INTO events (team, stage, kind, occurred) VALUES (?, ?, 'hint', ?)",
                            (team, row["stage"], int(time.time())))
            elif not con.execute("SELECT hint FROM stages WHERE team=? AND number=? AND hint=1",
                                 (team, row["stage"])).fetchone():
                raise Problem(409, "Подсказка открывается после двух ошибок на текущем этапе.")

    def select(self, team):
        with self.connect(write=True) as con:
            if team is not None and not con.execute("SELECT id FROM teams WHERE id=?", (team,)).fetchone():
                raise Problem(404, "Команда не найдена.")
            con.execute("UPDATE settings SET selected=? WHERE id=1", (team,))

    def mark_evidence(self, team, stage, confirmed):
        with self.connect(write=True) as con:
            row = con.execute("SELECT stage FROM teams WHERE id=?", (team,)).fetchone()
            if row is None or not 1 <= stage < row["stage"]:
                raise Problem(409, "Свидетельство можно проверить после принятия ответа.")
            con.execute("""
                INSERT INTO stages (team, number, evidence) VALUES (?, ?, ?)
                ON CONFLICT(team, number) DO UPDATE SET evidence=excluded.evidence
            """, (team, stage, int(confirmed)))

    def display(self):
        with self.connect() as con:
            total, selected = self.settings(con)
            payload = {"team": None, "event": None, "hint_available": False, "routes": self.routes(total), "led": None}
            if selected is not None:
                row = con.execute("SELECT * FROM teams WHERE id=?", (selected,)).fetchone()
                stages = self.stage_details(con, selected, total)
                events = self.events(con, selected, 1)
                payload["team"] = self.team(row, total, stages)
                payload["led"] = self.led_state(con, row, total, stages)
                payload["event"] = events[0] if events else None
                if row["stage"] <= total:
                    stage = stages[row["stage"] - 1]
                    payload["hint_available"] = stage["wrong"] >= 2 and not stage["hint"]
            return payload

    def export(self):
        with self.connect() as con:
            total, _ = self.settings(con)
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(("Команда", "Вариант", "Этап", "Событие", "Время UTC"))
            for row in con.execute("""
                SELECT teams.name, teams.variant, events.stage, events.kind, events.occurred
                FROM events JOIN teams ON teams.id=events.team ORDER BY events.id
            """):
                writer.writerow((row["name"], row["variant"], row["stage"], row["kind"], iso_time(row["occurred"])))
            writer.writerow(())
            writer.writerow(("Команда", "Вариант", "Принято этапов", "Ошибки", "Подсказки",
                             "Отметки преподавателя", "Баллы", "Начало UTC", "Окончание UTC"))
            for row in con.execute("SELECT * FROM teams ORDER BY id"):
                stages = self.stage_details(con, row["id"], total)
                status = self.team(row, total, stages)
                writer.writerow((status["name"], status["variant"], status["stage"] - 1, status["errors"],
                                 sum(item["hint"] for item in stages), sum(item["evidence"] for item in stages),
                                 status["score"], status["started"], iso_time(row["finished"])))
            return output.getvalue().encode("utf-8-sig")

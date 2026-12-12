"""Delivered chat text and optional per-channel continuity notes."""
import json
import sqlite3
from time import time
from contextlib import closing


class Sessions:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (channel TEXT PRIMARY KEY, turns TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS chat_archive "
                       "(channel TEXT PRIMARY KEY, summary TEXT NOT NULL, earlier TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS recent_failures "
                       "(message INTEGER PRIMARY KEY, channel TEXT NOT NULL, created REAL NOT NULL, note TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS sandbox_days (day TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS workshop_calls (day TEXT PRIMARY KEY, used INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS workshop_pages (day TEXT PRIMARY KEY, used INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS sandbox_retries (day TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS workshop_state (scope TEXT PRIMARY KEY, state TEXT NOT NULL)")
            db.commit()

    def workshop_remaining(self, day, limit, *, web=False):
        table = "workshop_pages" if web else "workshop_calls"
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(f"SELECT used FROM {table} WHERE day=?", (day,)).fetchone()
            return max(0, limit - (row[0] if row else 0))

    def take_workshop_call(self, day, limit, *, web=False):
        table = "workshop_pages" if web else "workshop_calls"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?, 0)", (day,))
            return bool(db.execute(f"UPDATE {table} SET used=used+1 WHERE day=? AND used<?",
                                   (day, limit)).rowcount)

    def claim_sandbox_day(self, day):
        with closing(sqlite3.connect(self.path)) as db:
            inserted = db.execute("INSERT OR IGNORE INTO sandbox_days VALUES (?)", (day,)).rowcount
            db.commit()
            return bool(inserted)

    def workshop_state(self, scope, state=None):
        with closing(sqlite3.connect(self.path)) as db:
            if state is not None:
                db.execute("INSERT OR REPLACE INTO workshop_state VALUES (?, ?)", (scope, json.dumps(state)))
                db.commit()
            row = db.execute("SELECT state FROM workshop_state WHERE scope=?", (scope,)).fetchone()
        return json.loads(row[0]) if row else {}

    def allow_workshop_retry(self, day):
        with closing(sqlite3.connect(self.path)) as db, db:
            first = db.execute("INSERT OR IGNORE INTO sandbox_retries VALUES (?)", (day,)).rowcount
            if first:
                db.execute("DELETE FROM sandbox_days WHERE day=?", (day,))
            return bool(first)

    def read(self, channel):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT turns FROM sessions WHERE channel=?", (str(channel),)).fetchone()
        return json.loads(row[0]) if row else []

    def record_failure(self, channel, message, note):
        now = time()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM recent_failures WHERE created <= ?", (now - 900,))
            db.execute("INSERT OR REPLACE INTO recent_failures VALUES (?, ?, ?, ?)", (message, str(channel), now, note))

    def recent_failures(self, channel, before):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT message, note FROM recent_failures WHERE channel=? AND message<? AND created>? "
                              "ORDER BY message DESC LIMIT 5", (str(channel), before, time() - 900)).fetchall()
        return [f"Botの処理記録（投稿ID {message}）: {note}" for message, note in reversed(rows)]

    def archive(self, channel):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT summary, earlier FROM chat_archive WHERE channel=?", (str(channel),)).fetchone()
        return (row[0], json.loads(row[1])) if row else ("", [])

    def summarize(self, channel, previous, earlier, summary):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE chat_archive SET summary=?, earlier='[]' "
                       "WHERE channel=? AND summary=? AND earlier=?",
                       (summary[:1200], str(channel), previous, json.dumps(earlier, ensure_ascii=False)))

    def append(self, channel, turns, question, answer, *, extended=False, archive_key=None):
        window = turns + [dict(role="user", content=question[:1600]),
                          dict(role="assistant", content=answer[:2400])]
        key = str(channel)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)",
                       (key, json.dumps(window[-12:], ensure_ascii=False)))
            if archive_key is not None:
                key = str(archive_key)
            if not extended:
                db.execute("DELETE FROM chat_archive WHERE channel=?", (key,))
            elif len(window) > 12:
                row = db.execute("SELECT earlier FROM chat_archive WHERE channel=?", (key,)).fetchone()
                earlier = (json.loads(row[0]) if row else []) + window[:-12]
                # Keep a bounded buffer even if the summarizer is unavailable.
                db.execute("INSERT INTO chat_archive VALUES (?, '', ?) "
                           "ON CONFLICT(channel) DO UPDATE SET earlier=excluded.earlier",
                           (key, json.dumps(earlier[-24:], ensure_ascii=False)))

"""Only delivered public bot turns are persisted, with a fixed per-channel window."""
import json
import sqlite3
from contextlib import closing


class Sessions:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (channel TEXT PRIMARY KEY, turns TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS sandbox_days (day TEXT PRIMARY KEY)")
            db.commit()

    def claim_sandbox_day(self, day):
        with closing(sqlite3.connect(self.path)) as db:
            inserted = db.execute("INSERT OR IGNORE INTO sandbox_days VALUES (?)", (day,)).rowcount
            db.commit()
            return bool(inserted)

    def read(self, channel):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT turns FROM sessions WHERE channel=?", (str(channel),)).fetchone()
        return json.loads(row[0]) if row else []

    def append(self, channel, turns, question, answer):
        window = (turns + [dict(role="user", content=question[:1600]),
                           dict(role="assistant", content=answer[:2400])])[-12:]
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)",
                       (str(channel), json.dumps(window, ensure_ascii=False)))
            db.commit()

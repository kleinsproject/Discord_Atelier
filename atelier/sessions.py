"""Only delivered public bot turns are persisted, with a fixed per-channel window."""
import json
import sqlite3
from calendar import monthrange
from datetime import timedelta
from contextlib import closing


def battery_cycle(day, renewal):
    if day.day < min(renewal, monthrange(day.year, day.month)[1]):
        day = day.replace(day=1) - timedelta(days=1)
    return day.strftime("%Y-%m")


class Sessions:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (channel TEXT PRIMARY KEY, turns TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS sandbox_days (day TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS battery (cycle TEXT PRIMARY KEY, spent REAL NOT NULL)")
            db.commit()

    def battery_spend(self, cycle, cost=0):
        with closing(sqlite3.connect(self.path)) as db:
            if cost:
                db.execute("INSERT INTO battery VALUES (?, ?) ON CONFLICT(cycle) DO UPDATE SET spent=spent+excluded.spent",
                           (cycle, cost))
                db.commit()
            row = db.execute("SELECT spent FROM battery WHERE cycle=?", (cycle,)).fetchone()
            return row[0] if row else 0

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

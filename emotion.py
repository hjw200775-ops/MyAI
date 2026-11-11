from datetime import datetime,timezone
import math
from threading import RLock

from memory import database_connection


DEFAULTS = {"happiness": 50.0, "sadness": 10.0, "anger": 5.0}
_lock = RLock()


def clamp(value):
    return max(0.0, min(100.0, float(value)))


def get_emotion():
    with _lock, database_connection() as conn:
        values=_base_emotion(conn)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_expression_event'").fetchone():
            from core.epistemic import source_current
            now=_now().timestamp();totals=dict.fromkeys(DEFAULTS,0.)
            for row in conn.execute('SELECT * FROM character_expression_event WHERE created<=? AND expires>? ORDER BY source_id DESC LIMIT 64',(now,now)):
                if not source_current(conn,row['source_id'],row['source_digest'],row['source_cid']):continue
                factor=(row['expires']-now)/(row['expires']-row['created'])
                for key in DEFAULTS:totals[key]+=row[key]*factor
            for key in DEFAULTS:values[key]=clamp(values[key]+max(-10,min(10,totals[key])))
    return values


def _base_emotion(conn):
    rows=conn.execute("SELECT name,value FROM emotion_state WHERE name IN ('happiness','sadness','anger')").fetchall()
    values = DEFAULTS.copy()
    values.update({row["name"]: clamp(row["value"]) for row in rows})
    return values


def _now():return datetime.now(timezone.utc)


def change_emotion(happiness=0, sadness=0, anger=0, *, source=None):
    deltas = {"happiness": happiness, "sadness": sadness, "anger": anger}
    if source is not None:
        from core.epistemic import source_digest,source_current
        from time_context import parse_timestamp
        now=_now().timestamp();when=parse_timestamp(source.get('created_at'))
        if when is None or not 0<=now-when.timestamp()<1800:return False
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in deltas.values()):return False
        digest=source_digest(source)
        with _lock,database_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not source_current(conn,source['id'],digest,source['conversation_id']):return False
            conn.execute('''CREATE TABLE IF NOT EXISTS character_expression_event (
                source_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                source_cid INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                source_digest TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL,
                happiness REAL NOT NULL,sadness REAL NOT NULL,anger REAL NOT NULL)''')
            conn.execute('DELETE FROM character_expression_event WHERE expires<=?',(now,))
            conn.execute('''INSERT OR IGNORE INTO character_expression_event VALUES(?,?,?,?,?,?,?,?)''',
                (source['id'],source['conversation_id'],digest,when.timestamp(),when.timestamp()+1800,
                 *(max(-3,min(3,deltas[k])) for k in DEFAULTS)))
            conn.execute('DELETE FROM character_expression_event WHERE source_id NOT IN (SELECT source_id FROM character_expression_event ORDER BY source_id DESC LIMIT 64)')
        return get_emotion()
    now = datetime.now().isoformat(timespec="seconds")
    with _lock, database_connection() as conn:
        current = _base_emotion(conn)
        for name, delta in deltas.items():
            value = clamp(current[name] + float(delta))
            conn.execute("""
                INSERT INTO emotion_state(name,value,updated_at) VALUES(?,?,?)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at
            """, (name, value, now))
    return get_emotion()

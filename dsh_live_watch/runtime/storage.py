"""Local history, versioned user rules, and durable agent work."""
from contextlib import contextmanager, closing
import json
from pathlib import Path
import sqlite3
import time
import uuid


class Storage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY, data TEXT NOT NULL, feedback TEXT
                );
                CREATE INDEX IF NOT EXISTS feedback_events ON events(feedback) WHERE feedback IS NOT NULL;
                CREATE TABLE IF NOT EXISTS tasks (
                    event_id TEXT PRIMARY KEY REFERENCES events(id),
                    created_at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                    worker TEXT, token TEXT, lease_until REAL,
                    attempts INTEGER NOT NULL DEFAULT 0, result TEXT, storyboard BLOB
                );
                CREATE INDEX IF NOT EXISTS task_state ON tasks(state, created_at);
                CREATE TABLE IF NOT EXISTS rules (
                    id TEXT NOT NULL, version INTEGER NOT NULL,
                    scope TEXT NOT NULL, text TEXT NOT NULL, enabled INTEGER NOT NULL,
                    PRIMARY KEY (id, version)
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "storyboard" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN storyboard BLOB")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def record(self, event: dict, decision: dict, *, storyboard: bytes | None = None) -> None:
        event_id = event["event_id"]
        with self.connection() as db:
            inserted = db.execute("INSERT OR IGNORE INTO events (id, data) VALUES (?, ?)",
                                  (event_id, json.dumps(event | decision, ensure_ascii=False)))
            if inserted.rowcount and decision["route"] == "deep":
                now = time.time()
                self._expire_tasks(db, now)
                payload = storyboard if storyboard and len(storyboard) <= 2_000_000 else None
                db.execute("INSERT INTO tasks (event_id, created_at, storyboard) VALUES (?, ?, ?)",
                           (event_id, now, payload))

    def event(self, event_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("""
                SELECT e.data, e.feedback, t.result, t.state
                FROM events e LEFT JOIN tasks t ON t.event_id = e.id
                WHERE e.id = ?
            """, (event_id,)).fetchone()
        if row is None:
            return None
        return dict(json.loads(row["data"]), feedback=row["feedback"],
                    agent_result=row["result"], agent_status=row["state"])

    def recent(self, count: int) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("""
                SELECT e.data, e.feedback, t.result, t.state
                FROM events e LEFT JOIN tasks t ON t.event_id = e.id
                ORDER BY e.rowid DESC LIMIT ?
            """, (count,)).fetchall()
        return [dict(json.loads(row["data"]), feedback=row["feedback"],
                     agent_result=row["result"], agent_status=row["state"]) for row in rows]

    def claim(self, worker: str, *, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        token = uuid.uuid4().hex
        lease_until = now + 120
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire_tasks(db, now)
            row = db.execute("""
                SELECT event_id, storyboard FROM tasks
                WHERE state = 'pending' OR (state = 'leased' AND lease_until <= ?)
                ORDER BY created_at LIMIT 1
            """, (now,)).fetchone()
            if row is None:
                return None
            event_id = row["event_id"]
            db.execute("""
                UPDATE tasks SET state = 'leased', worker = ?, token = ?, lease_until = ?,
                    attempts = attempts + 1 WHERE event_id = ?
            """, (worker, token, lease_until, event_id))
        return dict(task_id=event_id, event_id=event_id, lease_token=token,
                    lease_until=lease_until, event=self.event(event_id), storyboard=row["storyboard"])

    @staticmethod
    def _expire_tasks(db, now: float) -> None:
        db.execute("""
            UPDATE tasks SET state = 'expired', storyboard = NULL
            WHERE (state = 'pending' OR (state = 'leased' AND lease_until <= ?))
              AND (attempts >= 2 OR created_at < ?)
        """, (now, now - 600))

    def complete(self, event_id: str, token: str, status: str, summary: str,
                 *, now: float | None = None) -> str | None:
        if status not in ("done", "failed"):
            return None
        now = time.time() if now is None else now
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state, token, lease_until, result FROM tasks WHERE event_id = ?",
                             (event_id,)).fetchone()
            if row is None or row["token"] != token:
                return None
            if row["state"] in ("done", "failed"):
                return "already_stored" if row["state"] == status and row["result"] == summary else None
            if row["state"] != "leased" or row["lease_until"] <= now:
                return None
            db.execute("UPDATE tasks SET state = ?, result = ?, storyboard = NULL WHERE event_id = ?",
                       (status, summary, event_id))
        return "stored"

    def feedback(self, event_id: str, value: str) -> bool:
        if value not in ("useful", "false_alarm", "missed"):
            raise ValueError("未知反馈类型")
        with self.connection() as db:
            return bool(db.execute("UPDATE events SET feedback = ? WHERE id = ?",
                                   (value, event_id)).rowcount)

    def recent_feedback(self, scope: str) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("""
                SELECT feedback, json_extract(data, '$.summary') AS summary
                FROM events WHERE feedback IS NOT NULL
                AND lower(coalesce(json_extract(data, '$.process'),json_extract(data, '$.source'))) = ?
                AND length(json_extract(data, '$.summary')) > 0
                ORDER BY rowid DESC LIMIT 3
            """, (scope,)).fetchall()
        return [dict(row) for row in rows]

    def rules(self, scope: str | None) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("""
                SELECT r.* FROM rules r JOIN
                    (SELECT id, MAX(version) AS version FROM rules GROUP BY id) latest
                    USING (id, version)
                WHERE (? IS NULL OR (r.enabled AND r.scope IN ('*', ?)))
                ORDER BY r.rowid DESC
            """, (scope, scope)).fetchall()
        return [dict(row) for row in rows]

    def save_rule(self, scope: str, text: str, *, rule_id: str | None = None,
                  enabled: bool = True) -> dict:
        scope, text = scope.casefold().strip(), text.strip()
        if not scope or len(scope) > 160 or not text or len(text) > 600:
            raise ValueError("请填写适用场景（最多 160 字）和规则（最多 600 字）")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if rule_id is None:
                rule_id, version = uuid.uuid4().hex, 1
            else:
                row = db.execute("SELECT MAX(version) FROM rules WHERE id = ?", (rule_id,)).fetchone()
                if row[0] is None:
                    raise ValueError("未找到该规则")
                version = row[0] + 1
            db.execute("INSERT INTO rules VALUES (?, ?, ?, ?, ?)",
                       (rule_id, version, scope, text, int(enabled)))
        return dict(id=rule_id, version=version, scope=scope, text=text, enabled=enabled)

    def restore_rule(self, rule_id: str, version: int) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT scope, text, enabled FROM rules WHERE id = ? AND version = ?",
                             (rule_id, version)).fetchone()
        if row is None:
            raise ValueError("未找到该版本")
        return self.save_rule(row["scope"], row["text"], rule_id=rule_id, enabled=bool(row["enabled"]))

"""SQLite-persisted multi-thread chat history per signed-in workspace."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone

from app.accounts import database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _title_from_question(question: str) -> str:
    clean = " ".join(question.strip().split())
    if not clean:
        return "New chat"
    return (clean[:56] + "…") if len(clean) > 56 else clean


def _ensure_tables(db) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS chat_threads (
            id TEXT PRIMARY KEY,
            company TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,
            thread_id TEXT,
            question TEXT NOT NULL,
            response TEXT NOT NULL,
            planned_calls TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cols = {row["name"] for row in db.execute("PRAGMA table_info(chat_messages)").fetchall()}
    if "thread_id" not in cols:
        db.execute("ALTER TABLE chat_messages ADD COLUMN thread_id TEXT")


def _adopt_legacy_messages(db, company_id: str) -> None:
    """Wrap any pre-thread messages for this company into a single saved thread."""
    row = db.execute(
        "SELECT MIN(created_at) AS first_at, MAX(created_at) AS last_at, COUNT(*) AS cnt "
        "FROM chat_messages WHERE company=? AND (thread_id IS NULL OR thread_id='')",
        (company_id,),
    ).fetchone()
    if not row or not row["cnt"]:
        return
    first_q = db.execute(
        "SELECT question FROM chat_messages WHERE company=? AND (thread_id IS NULL OR thread_id='') ORDER BY id ASC LIMIT 1",
        (company_id,),
    ).fetchone()
    thread_id = secrets.token_hex(8)
    title = _title_from_question(first_q["question"]) if first_q else "Previous chat"
    db.execute(
        "INSERT INTO chat_threads(id, company, title, created_at, updated_at) VALUES (?,?,?,?,?)",
        (thread_id, company_id, title, row["first_at"] or _now(), row["last_at"] or _now()),
    )
    db.execute(
        "UPDATE chat_messages SET thread_id=? WHERE company=? AND (thread_id IS NULL OR thread_id='')",
        (thread_id, company_id),
    )


def list_threads(company_id: str, limit: int = 50) -> list[dict]:
    with database() as db:
        _ensure_tables(db)
        _adopt_legacy_messages(db, company_id)
        rows = db.execute(
            """SELECT t.id, t.title, t.created_at, t.updated_at, COUNT(m.id) AS message_count
               FROM chat_threads t
               LEFT JOIN chat_messages m ON m.thread_id = t.id AND m.company = t.company
               WHERE t.company = ?
               GROUP BY t.id
               ORDER BY t.updated_at DESC, t.rowid DESC
               LIMIT ?""",
            (company_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_thread(company_id: str, thread_id: str) -> dict | None:
    with database() as db:
        _ensure_tables(db)
        row = db.execute(
            "SELECT id, title, created_at, updated_at FROM chat_threads WHERE id=? AND company=?",
            (thread_id, company_id),
        ).fetchone()
    return dict(row) if row else None


def create_thread(company_id: str, title: str = "New chat") -> dict:
    thread_id = secrets.token_hex(8)
    now = _now()
    clean_title = _title_from_question(title) if title and title.strip() else "New chat"
    with database() as db:
        _ensure_tables(db)
        db.execute(
            "INSERT INTO chat_threads(id, company, title, created_at, updated_at) VALUES (?,?,?,?,?)",
            (thread_id, company_id, clean_title, now, now),
        )
    return {"id": thread_id, "title": clean_title, "created_at": now, "updated_at": now, "message_count": 0}


def append_turn(company_id: str, question: str, response: dict, planned_calls: list[dict],
                thread_id: str | None = None) -> dict:
    timestamp = _now()
    with database() as db:
        _ensure_tables(db)
        _adopt_legacy_messages(db, company_id)
        thread = None
        if thread_id:
            thread = db.execute(
                "SELECT id, title FROM chat_threads WHERE id=? AND company=?",
                (thread_id, company_id),
            ).fetchone()
        if not thread:
            thread_id = secrets.token_hex(8)
            title = _title_from_question(question)
            db.execute(
                "INSERT INTO chat_threads(id, company, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                (thread_id, company_id, title, timestamp, timestamp),
            )
        else:
            title = thread["title"]
            existing_count = db.execute(
                "SELECT COUNT(*) AS cnt FROM chat_messages WHERE thread_id=? AND company=?",
                (thread_id, company_id),
            ).fetchone()["cnt"]
            if existing_count == 0 and title == "New chat":
                title = _title_from_question(question)
            db.execute(
                "UPDATE chat_threads SET title=?, updated_at=? WHERE id=? AND company=?",
                (title, timestamp, thread_id, company_id),
            )
        cursor = db.execute(
            "INSERT INTO chat_messages(company, thread_id, question, response, planned_calls, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (company_id, thread_id, question, json.dumps(response), json.dumps(planned_calls), timestamp),
        )
        turn_id = cursor.lastrowid
    return {
        "id": turn_id,
        "thread_id": thread_id,
        "thread_title": title,
        "question": question,
        "response": response,
        "planned_calls": planned_calls,
        "created_at": timestamp,
    }


def load_turns(company_id: str, thread_id: str | None = None, limit: int = 30) -> list[dict]:
    with database() as db:
        _ensure_tables(db)
        _adopt_legacy_messages(db, company_id)
        if thread_id is None:
            latest = db.execute(
                "SELECT id FROM chat_threads WHERE company=? ORDER BY updated_at DESC, rowid DESC LIMIT 1",
                (company_id,),
            ).fetchone()
            if not latest:
                return []
            thread_id = latest["id"]
        rows = db.execute(
            """SELECT id, thread_id, question, response, planned_calls, created_at
               FROM chat_messages WHERE company=? AND thread_id=? ORDER BY id DESC LIMIT ?""",
            (company_id, thread_id, limit),
        ).fetchall()
    turns = []
    for row in reversed(rows):
        turns.append({
            "id": row["id"],
            "thread_id": row["thread_id"],
            "question": row["question"],
            "response": json.loads(row["response"]),
            "planned_calls": json.loads(row["planned_calls"]),
            "created_at": row["created_at"],
        })
    return turns


def delete_thread(company_id: str, thread_id: str) -> bool:
    with database() as db:
        _ensure_tables(db)
        cur = db.execute("DELETE FROM chat_threads WHERE id=? AND company=?", (thread_id, company_id))
        if cur.rowcount == 0:
            return False
        db.execute("DELETE FROM chat_messages WHERE thread_id=? AND company=?", (thread_id, company_id))
        return True


def clear_turns(company_id: str) -> None:
    with database() as db:
        _ensure_tables(db)
        db.execute("DELETE FROM chat_messages WHERE company=?", (company_id,))
        db.execute("DELETE FROM chat_threads WHERE company=?", (company_id,))


def history_for_llm(turns: list[dict], limit: int = 6) -> list[dict]:
    """Compact conversation window for planner and synthesizer context."""
    recent = turns[-limit:]
    out = []
    for t in recent:
        resp = t["response"]
        summary = (resp.get("answer") or "")[:500]
        out.append({
            "question": t["question"],
            "question_kind": resp.get("question_kind"),
            "tools_used": [c.get("name") for c in t.get("planned_calls", [])],
            "answer_summary": summary,
        })
    return out


def last_tool_calls(turns: list[dict]) -> list[dict]:
    for t in reversed(turns):
        if t.get("planned_calls"):
            return t["planned_calls"]
    return []

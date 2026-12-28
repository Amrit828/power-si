"""SQLite-persisted multi-turn chat history per signed-in workspace."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from app.accounts import database


def _ensure_table(db) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,
            question TEXT NOT NULL,
            response TEXT NOT NULL,
            planned_calls TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)


def append_turn(company_id: str, question: str, response: dict, planned_calls: list[dict]) -> dict:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with database() as db:
        _ensure_table(db)
        cursor = db.execute(
            "INSERT INTO chat_messages(company, question, response, planned_calls, created_at) VALUES (?,?,?,?,?)",
            (company_id, question, json.dumps(response), json.dumps(planned_calls), timestamp),
        )
        turn_id = cursor.lastrowid
    return {
        "id": turn_id,
        "question": question,
        "response": response,
        "planned_calls": planned_calls,
        "created_at": timestamp,
    }


def load_turns(company_id: str, limit: int = 30) -> list[dict]:
    with database() as db:
        _ensure_table(db)
        rows = db.execute(
            """SELECT id, question, response, planned_calls, created_at
               FROM chat_messages WHERE company=? ORDER BY id DESC LIMIT ?""",
            (company_id, limit),
        ).fetchall()
    turns = []
    for row in reversed(rows):
        turns.append({
            "id": row["id"],
            "question": row["question"],
            "response": json.loads(row["response"]),
            "planned_calls": json.loads(row["planned_calls"]),
            "created_at": row["created_at"],
        })
    return turns


def clear_turns(company_id: str) -> None:
    with database() as db:
        _ensure_table(db)
        db.execute("DELETE FROM chat_messages WHERE company=?", (company_id,))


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

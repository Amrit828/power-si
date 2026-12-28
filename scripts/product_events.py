"""Optional Python backend adapter. The customer's app owns this SQLite connection."""

from datetime import UTC, datetime

from intellim.collection import FEATURES, FUNNEL, token


def install(db):
    """Create the local outbox once. psi_control defines the closed reporting range."""
    db.execute("""CREATE TABLE IF NOT EXISTS psi_outbox (
        event_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, actor_id TEXT NOT NULL,
        account_id TEXT, kind TEXT NOT NULL, feature TEXT)""")
    db.execute("""CREATE VIEW IF NOT EXISTS psi_events AS
        SELECT * FROM psi_outbox
        WHERE substr(occurred_at,1,10) > (SELECT min(day) FROM psi_control)
          AND substr(occurred_at,1,10) <= (SELECT max(day) FROM psi_control)""")


def record(db, *, allowed, event_id, occurred_at, actor_id, kind, account_id=None, feature=None):
    """Call after the app has checked permissions and excluded bots and staff."""
    if allowed is not True:
        return False
    if not isinstance(occurred_at, datetime) or occurred_at.tzinfo is None:
        raise ValueError("A timezone-aware event time is required.")
    if kind in FEATURES:
        token(feature)
        token(account_id)
    elif kind not in FUNNEL or feature is not None:
        raise ValueError("Unsupported event or feature.")
    values = (token(event_id), occurred_at.astimezone(UTC).isoformat(), token(actor_id),
              token(account_id) if account_id is not None else None, kind, feature)
    result = db.execute("INSERT INTO psi_outbox VALUES(?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING", values)
    if result.rowcount:
        return True
    if tuple(db.execute("SELECT * FROM psi_outbox WHERE event_id=?", (event_id,)).fetchone()) != values:
        raise ValueError("The event ID was reused with different fields.")
    return False

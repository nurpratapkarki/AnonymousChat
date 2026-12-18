from __future__ import annotations

import sqlite3


def initialize_schema(db: sqlite3.Connection, now: float) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)""")
    # Kept as a read-compatible legacy table so an upgrade does
    # not discard pre-existing bans while new records use the
    # normalized moderation_bans table below.
    db.execute("""CREATE TABLE IF NOT EXISTS ip_moderation (
                ip TEXT PRIMARY KEY, violations INTEGER NOT NULL,
                banned_until REAL NOT NULL)""")
    # Preserve the old table and add columns rather than rewriting it.
    db.execute("""CREATE TABLE IF NOT EXISTS message_events (
                id INTEGER PRIMARY KEY, ip TEXT NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'accepted', fingerprint TEXT,
                occurred_at REAL NOT NULL)""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(message_events)")}
    if "event_type" not in columns:
        db.execute(
            "ALTER TABLE message_events ADD COLUMN event_type TEXT NOT NULL DEFAULT 'accepted'"
        )
    if "fingerprint" not in columns:
        db.execute("ALTER TABLE message_events ADD COLUMN fingerprint TEXT")
    # Do not use executescript here: sqlite3 implicitly commits
    # before it runs one, which would weaken migration atomicity.
    for statement in """
                CREATE INDEX IF NOT EXISTS message_events_ip_type_time
                  ON message_events (ip, event_type, occurred_at);
                CREATE INDEX IF NOT EXISTS message_events_ip_fingerprint_time
                  ON message_events (ip, fingerprint, occurred_at);
                CREATE INDEX IF NOT EXISTS message_events_time ON message_events (occurred_at);
                CREATE TABLE IF NOT EXISTS connection_events (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL, occurred_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS connection_events_ip_type_time
                  ON connection_events (ip, event_type, occurred_at);
                CREATE INDEX IF NOT EXISTS connection_events_time ON connection_events (occurred_at);
                CREATE TABLE IF NOT EXISTS moderation_violations (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL,
                  reason TEXT NOT NULL, occurred_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS violations_ip_time ON moderation_violations (ip, occurred_at);
                CREATE TABLE IF NOT EXISTS ip_moderation_state (
                  ip TEXT PRIMARY KEY, cooldown_until REAL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS moderation_bans (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, starts_at REAL NOT NULL, ends_at REAL,
                  reason TEXT NOT NULL, source TEXT NOT NULL, created_at REAL NOT NULL,
                  revoked_at REAL, expired_logged_at REAL);
                CREATE INDEX IF NOT EXISTS bans_ip_active ON moderation_bans (ip, revoked_at, ends_at);
                CREATE TABLE IF NOT EXISTS moderation_audit_events (
                  event_id TEXT PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL,
                  reason TEXT NOT NULL, occurred_at REAL NOT NULL, duration REAL,
                  source TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS audit_ip_time ON moderation_audit_events (ip, occurred_at);
                CREATE INDEX IF NOT EXISTS audit_time ON moderation_audit_events (occurred_at);
                CREATE TABLE IF NOT EXISTS suspicion_scores (
                  ip TEXT PRIMARY KEY, score REAL NOT NULL, updated_at REAL NOT NULL);
            """.split(";"):
        if statement.strip():
            db.execute(statement)
    db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?, ?)", (1, now))

    # Version 2: identities are now hashed, so old raw-IP rows are useless
    # and must not stay on disk.
    if db.execute("SELECT 1 FROM schema_migrations WHERE version = 2").fetchone() is None:
        for table in (
            "ip_moderation",
            "message_events",
            "connection_events",
            "moderation_violations",
            "ip_moderation_state",
            "moderation_bans",
            "moderation_audit_events",
            "suspicion_scores",
        ):
            db.execute(f"DELETE FROM {table}")
        db.execute("INSERT INTO schema_migrations VALUES (?, ?)", (2, now))
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATABASE = Path(os.environ.get("NETPULSE_DB", Path(__file__).with_name("netpulse.sqlite3")))
TCP_ALERT_FAILURES = 3


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def connect():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    with connect() as db:
        db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS hosts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                address TEXT NOT NULL,
                port INTEGER
            );
            CREATE UNIQUE INDEX IF NOT EXISTS hosts_target ON hosts(address, coalesce(port, 0));
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY,
                host_id INTEGER NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
                checked_at TEXT NOT NULL,
                icmp TEXT NOT NULL,
                tcp TEXT,
                latency_ms REAL,
                loss_pct REAL,
                detail TEXT
            );
            CREATE INDEX IF NOT EXISTS checks_by_host ON checks(host_id, checked_at DESC);
            CREATE TABLE IF NOT EXISTS tcp_alerts (
                id INTEGER PRIMARY KEY,
                host_id INTEGER NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
                opened_at TEXT NOT NULL,
                recovered_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_open_tcp_alert
                ON tcp_alerts(host_id) WHERE recovered_at IS NULL;
        """)


def hosts():
    with connect() as db:
        return [dict(row) for row in db.execute("SELECT * FROM hosts ORDER BY id")]


def dashboard():
    with connect() as db:
        rows = db.execute("""
            SELECT h.*, c.checked_at, c.icmp, c.tcp, c.latency_ms, c.loss_pct, c.detail
            FROM hosts h LEFT JOIN checks c ON c.id = (
                SELECT id FROM checks WHERE host_id = h.id ORDER BY checked_at DESC, id DESC LIMIT 1
            ) ORDER BY h.id
        """)
        return [dict(row) for row in rows]


def save_check(host_id, result):
    checked_at = timestamp()
    with connect() as db:
        inserted = db.execute("""
            INSERT INTO checks(host_id, checked_at, icmp, tcp, latency_ms, loss_pct, detail)
            SELECT id, ?, ?, ?, ?, ?, ? FROM hosts WHERE id = ?
        """, (
            checked_at, result["icmp"], result["tcp"], result["latency_ms"],
            result["loss_pct"], result["detail"], host_id,
        ))
        if inserted.rowcount and result["tcp"] in ("online", "offline"):
            return update_tcp_alert(db, host_id, result["tcp"], checked_at)


def update_tcp_alert(db, host_id, tcp, checked_at):
    active = db.execute(
        "SELECT id FROM tcp_alerts WHERE host_id = ? AND recovered_at IS NULL", (host_id,)
    ).fetchone()
    if tcp == "online":
        if active:
            db.execute("UPDATE tcp_alerts SET recovered_at = ? WHERE id = ?", (checked_at, active["id"]))
            return "recovered"
        return
    if active:
        return

    recent = [row["tcp"] for row in db.execute("""
        SELECT tcp FROM checks WHERE host_id = ?
        ORDER BY checked_at DESC, id DESC LIMIT ?
    """, (host_id, TCP_ALERT_FAILURES))]
    if recent == ["offline"] * TCP_ALERT_FAILURES:
        db.execute("INSERT INTO tcp_alerts(host_id, opened_at) VALUES (?, ?)", (host_id, checked_at))
        return "opened"


def tcp_alerts():
    with connect() as db:
        rows = db.execute("""
            SELECT a.id, a.host_id, a.opened_at, a.recovered_at,
                   h.name, h.address, h.port, c.icmp, c.checked_at
            FROM tcp_alerts a JOIN hosts h ON h.id = a.host_id
            LEFT JOIN checks c ON c.id = (
                SELECT id FROM checks WHERE host_id = h.id ORDER BY checked_at DESC, id DESC LIMIT 1
            )
            WHERE a.recovered_at IS NULL
               OR a.id IN (
                   SELECT id FROM tcp_alerts WHERE recovered_at IS NOT NULL
                   ORDER BY recovered_at DESC, id DESC LIMIT 100
               )
            ORDER BY a.recovered_at IS NOT NULL, coalesce(a.recovered_at, a.opened_at) DESC, a.id DESC
        """)
        return [dict(row) for row in rows]


def checks_in_window(host_id, hours):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    with connect() as db:
        if db.execute("SELECT 1 FROM hosts WHERE id = ?", (host_id,)).fetchone() is None:
            return None
        rows = [dict(row) for row in db.execute("""
            SELECT checked_at, icmp, tcp, latency_ms, loss_pct FROM checks
            WHERE host_id = ? AND checked_at >= ? ORDER BY checked_at, id
        """, (host_id, start.isoformat(timespec="milliseconds")))]
    return start, now, rows


def history(host_id, hours):
    window = checks_in_window(host_id, hours)
    if window is None:
        return None
    start, now, rows = window
    icmp = [row["icmp"] for row in rows if row["icmp"] != "error"]
    tcp = [row["tcp"] for row in rows if row["tcp"] in ("online", "offline")]
    groups = {}
    bucket_seconds = max(1, hours * 3600 // 120)
    for row in rows:
        dt = datetime.fromisoformat(row["checked_at"])
        index = int((dt - start).total_seconds() / bucket_seconds)
        groups.setdefault(index, []).append(row)

    points = []
    for group in groups.values():
        point = {"checked_at": group[0]["checked_at"]}
        for key in ("latency_ms", "loss_pct"):
            values = [row[key] for row in group if row[key] is not None]
            point[key] = round(sum(values) / len(values), 2) if values else None
        points.append(point)
    return {
        "points": points, "checks": len(rows), "start": start.isoformat(), "end": now.isoformat(),
        "icmp_uptime": round(100 * sum(status != "offline" for status in icmp) / len(icmp), 1) if icmp else None,
        "tcp_uptime": round(100 * tcp.count("online") / len(tcp), 1) if tcp else None,
    }

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import inventory
import local_discovery
from storage import connect, timestamp

LOG = logging.getLogger(__name__)
DEFAULT_INTERVAL = 5
SCAN_POLL_SECONDS = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS network_scan_schedules (
    network TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    last_attempt TEXT,
    last_error TEXT
);
"""


def initialize():
    with connect() as db:
        db.executescript(SCHEMA)


def scan_preferences(key):
    with connect() as db:
        row = db.execute("SELECT * FROM network_scan_schedules WHERE network = ?", (key,)).fetchone()
    if row is None:
        return {"enabled": False, "minutes": DEFAULT_INTERVAL, "last_attempt": None, "last_error": None}
    return {**dict(row), "enabled": bool(row["enabled"])}


def set_scan_preferences(key, enabled, minutes):
    with connect() as db:
        db.execute("""
            INSERT INTO network_scan_schedules(network, enabled, minutes) VALUES (?, ?, ?)
            ON CONFLICT(network) DO UPDATE SET enabled = excluded.enabled, minutes = excluded.minutes,
                last_attempt = CASE WHEN network_scan_schedules.enabled = 0 AND excluded.enabled = 1
                    THEN NULL ELSE network_scan_schedules.last_attempt END,
                last_error = CASE WHEN excluded.enabled = 1 AND network_scan_schedules.enabled = 0
                    THEN NULL ELSE network_scan_schedules.last_error END
        """, (key, enabled, minutes))


def next_run(preferences):
    if not preferences["enabled"]:
        return None
    if preferences["last_attempt"] is None:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(preferences["last_attempt"]) + timedelta(minutes=preferences["minutes"])


def due_networks():
    with connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM network_scan_schedules WHERE enabled = 1")]
    now = datetime.now(timezone.utc)
    return [row["network"] for row in rows if row["last_attempt"] is None or next_run(row) <= now]


def record_attempt(key, error=None):
    with connect() as db:
        if error is None:
            db.execute("UPDATE network_scan_schedules SET last_attempt = ?, last_error = NULL WHERE network = ?",
                       (timestamp(), key))
        else:
            db.execute("UPDATE network_scan_schedules SET last_error = ? WHERE network = ?", (error, key))


class ScanBusy(Exception):
    pass


class NetworkUnavailable(Exception):
    pass


class ScanCoordinator:
    def __init__(self, identity):
        self.identity = identity
        self.lock = asyncio.Lock()
        self.active_key = None

    def state(self, key):
        preferences = scan_preferences(key)
        due = next_run(preferences)
        return {**preferences, "next_run": due.isoformat() if due else None, "scanning": self.active_key == key, "busy": self.lock.locked()}

    def schedules(self):
        with connect() as db:
            keys = [row["network"] for row in db.execute("SELECT network FROM network_scan_schedules WHERE enabled = 1")]
        return [self.state(key) for key in keys]

    async def scan(self, network_id=None, key=None):
        if self.lock.locked():
            raise ScanBusy("Já há uma descoberta de rede em andamento.")
        async with self.lock:
            self.active_key = key
            if key:
                record_attempt(key)
            try:
                networks = await local_discovery.links()
                selected = next((item for item in networks if
                                 (item["id"] == network_id if network_id else inventory.network_key(item) == key)), None)
                if selected is None:
                    raise NetworkUnavailable("Rede local indisponível. Conecte a interface ou atualize a lista.")
                key = inventory.network_key(selected)
                self.active_key = key
                if network_id:
                    record_attempt(key)
                result = await local_discovery.scan(selected, networks)
                # Refresh only after a complete, successful scan.
                inventory.record_scan(key, result["devices"], result["updated_at"])
                self.identity.queue(key, selected["address"], replace=True)
                return {**result, "network_key": key}
            except NetworkUnavailable as exc:
                if key:
                    record_attempt(key, str(exc))
                raise
            except (OSError, TimeoutError, ValueError) as exc:
                if key:
                    record_attempt(key, "A descoberta falhou. Verifique a conexão.")
                raise
            finally:
                self.active_key = None

    async def periodic(self):
        while True:
            for key in due_networks():
                # The user may have paused a schedule while another scan ran.
                if key not in due_networks():
                    continue
                try:
                    await self.scan(key=key)
                except ScanBusy:
                    break
                except (OSError, TimeoutError, ValueError, NetworkUnavailable):
                    LOG.warning("A descoberta automática falhou para uma interface configurada.", exc_info=True)
            await asyncio.sleep(SCAN_POLL_SECONDS)

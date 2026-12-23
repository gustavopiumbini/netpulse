import asyncio
import importlib.util
import logging
import sys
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
CREATE TABLE IF NOT EXISTS notification_preferences (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    enabled INTEGER NOT NULL
);
INSERT OR IGNORE INTO notification_preferences(id, enabled) VALUES (1, 0);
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


def notifications_enabled():
    with connect() as db:
        return bool(db.execute("SELECT enabled FROM notification_preferences WHERE id = 1").fetchone()[0])


def set_notifications(enabled):
    with connect() as db:
        db.execute("UPDATE notification_preferences SET enabled = ? WHERE id = 1", (enabled,))


def notification_supported():
    return sys.platform == "win32" and importlib.util.find_spec("windows_toasts") is not None


def show_windows_toast(title, message):
    from windows_toasts import Toast, WindowsToaster

    toaster = WindowsToaster("NetPulse")
    toast = Toast()
    toast.text_fields = [title, message]
    toaster.show_toast(toast)
    setting = getattr(toaster, "notification_setting", None)
    if setting is not None and setting.name.casefold() != "enabled":
        raise RuntimeError("As notificações estão desativadas nas configurações do Windows.")


class Notifications:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.send_lock = asyncio.Lock()
        self.last_error = None

    def state(self):
        return {
            "enabled": notifications_enabled(), "supported": notification_supported(),
            "last_error": self.last_error,
        }

    def publish(self, title, message):
        if notifications_enabled() and notification_supported():
            self.queue.put_nowait((title, message))

    async def send(self, title, message):
        async with self.send_lock:
            try:
                await asyncio.to_thread(show_windows_toast, title, message)
                self.last_error = None
                return True
            except Exception as exc:
                LOG.warning("Falha na notificação nativa: %s", exc)
                self.last_error = "O Windows não confirmou a notificação. Verifique as permissões de notificações do sistema."
                return False

    async def worker(self):
        while True:
            title, message = await self.queue.get()
            try:
                if notifications_enabled():
                    await self.send(title, message)
            finally:
                self.queue.task_done()


class ScanBusy(Exception):
    pass


class NetworkUnavailable(Exception):
    pass


class ScanCoordinator:
    def __init__(self, identity, notifications):
        self.identity = identity
        self.notifications = notifications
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
                new_devices = inventory.record_scan(key, result["devices"], result["updated_at"])
                self.identity.queue(key, selected["address"], replace=True)
                if new_devices:
                    first = new_devices[0]
                    message = " / ".join(first["addresses"]) + " · " + first["mac"]
                    if len(new_devices) > 1:
                        message += " e mais " + str(len(new_devices) - 1) + ". Consulte o inventário."
                    self.notifications.publish(
                        "Novo aparelho na rede" if len(new_devices) == 1 else f"{len(new_devices)} aparelhos novos na rede",
                        message,
                    )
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

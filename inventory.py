import json

from storage import connect, timestamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS network_inventory (
    id INTEGER PRIMARY KEY,
    network TEXT NOT NULL,
    mac TEXT NOT NULL,
    addresses TEXT NOT NULL,
    alias TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    present INTEGER NOT NULL,
    UNIQUE(network, mac)
);
CREATE TABLE IF NOT EXISTS network_events (
    id INTEGER PRIMARY KEY,
    device_id INTEGER NOT NULL REFERENCES network_inventory(id),
    occurred_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    before_addresses TEXT,
    after_addresses TEXT
);
CREATE INDEX IF NOT EXISTS inventory_events_by_device ON network_events(device_id);
CREATE TABLE IF NOT EXISTS network_observations (
    network TEXT PRIMARY KEY,
    last_scan TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS network_identities (
    device_id INTEGER PRIMARY KEY REFERENCES network_inventory(id) ON DELETE CASCADE,
    addresses TEXT NOT NULL,
    hostname TEXT,
    source TEXT,
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS network_known_devices (
    device_id INTEGER PRIMARY KEY REFERENCES network_inventory(id) ON DELETE CASCADE
);
"""


def initialize():
    with connect() as db:
        db.executescript(SCHEMA)


def network_key(link):
    interface_index = link["id"].split("-", 1)[0]
    return f'{interface_index}/{link["subnet"]}'


def record_scan(key, devices, scanned_at):
    found = {}
    for device in devices:
        found.setdefault(device["mac"], set()).add(device["address"])

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        known = {
            row["mac"]: row
            for row in db.execute("SELECT * FROM network_inventory WHERE network = ?", (key,))
        }
        events = []
        new_devices = []
        for mac, addresses in sorted(found.items()):
            current = json.dumps(sorted(addresses))
            previous = known.pop(mac, None)
            if previous is None:
                cursor = db.execute("""
                    INSERT INTO network_inventory(network, mac, addresses, first_seen, last_seen, present)
                    VALUES (?, ?, ?, ?, ?, 1)
                """, (key, mac, current, scanned_at, scanned_at))
                events.append((cursor.lastrowid, scanned_at, "new", None, current))
                new_devices.append({"mac": mac, "addresses": sorted(addresses)})
                continue
            device_id = previous["id"]
            db.execute(
                "UPDATE network_inventory SET addresses = ?, last_seen = ?, present = 1 WHERE id = ?",
                (current, scanned_at, device_id),
            )
            if not previous["present"]:
                events.append((device_id, scanned_at, "returned", None, current))
            if previous["addresses"] != current:
                events.append((device_id, scanned_at, "ip_changed", previous["addresses"], current))

        for previous in known.values():
            if previous["present"]:
                db.execute("UPDATE network_inventory SET present = 0 WHERE id = ?", (previous["id"],))
                events.append((previous["id"], scanned_at, "not_seen", previous["addresses"], None))

        db.executemany("""
            INSERT INTO network_events(device_id, occurred_at, kind, before_addresses, after_addresses)
            VALUES (?, ?, ?, ?, ?)
        """, events)
        db.execute("""
            INSERT INTO network_observations(network, last_scan) VALUES (?, ?)
            ON CONFLICT(network) DO UPDATE SET last_scan = excluded.last_scan
        """, (key, scanned_at))
        return new_devices


def snapshot(key):
    with connect() as db:
        db.execute("BEGIN")
        last_scan = db.execute(
            "SELECT last_scan FROM network_observations WHERE network = ?", (key,)
        ).fetchone()
        devices = [dict(row) for row in db.execute("""
            SELECT d.id, d.mac, d.addresses, d.alias, d.first_seen, d.last_seen, d.present,
                   i.hostname, i.source AS hostname_source, k.device_id IS NOT NULL AS recognized
            FROM network_inventory d LEFT JOIN network_identities i
              ON i.device_id = d.id AND i.addresses = d.addresses
            LEFT JOIN network_known_devices k ON k.device_id = d.id
            WHERE d.network = ?
            ORDER BY d.present DESC, d.last_seen DESC, d.id
        """, (key,))]
        events = [dict(row) for row in db.execute("""
            SELECT e.id, e.kind, e.occurred_at, e.before_addresses, e.after_addresses, d.mac, d.alias
            FROM network_events e JOIN network_inventory d ON d.id = e.device_id
            WHERE d.network = ? ORDER BY e.occurred_at DESC, e.id DESC LIMIT 100
        """, (key,))]

    for device in devices:
        device["addresses"] = json.loads(device["addresses"])
        device["present"] = bool(device["present"])
        device["recognized"] = bool(device["recognized"])
    for event in events:
        for field in ("before_addresses", "after_addresses"):
            event[field] = json.loads(event[field]) if event[field] else []
    return {"devices": devices, "events": events, "last_scan": last_scan["last_scan"] if last_scan else None}


def set_alias(device_id, alias):
    with connect() as db:
        return db.execute("UPDATE network_inventory SET alias = ? WHERE id = ?", (alias, device_id)).rowcount == 1


def set_recognized(device_id, recognized):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM network_inventory WHERE id = ?", (device_id,)).fetchone():
            return False
        if recognized:
            db.execute("INSERT OR IGNORE INTO network_known_devices(device_id) VALUES (?)", (device_id,))
        else:
            db.execute("DELETE FROM network_known_devices WHERE device_id = ?", (device_id,))
        return True


def identity_targets(key, cutoff):
    with connect() as db:
        return [dict(row) for row in db.execute("""
            SELECT d.id, d.addresses FROM network_inventory d
            LEFT JOIN network_identities i
              ON i.device_id = d.id AND i.addresses = d.addresses AND i.checked_at >= ?
            WHERE d.network = ? AND d.present = 1 AND i.device_id IS NULL
        """, (cutoff, key))]


def save_identity(device, hostname, source):
    with connect() as db:
        db.execute("""
            INSERT INTO network_identities(device_id, addresses, hostname, source, checked_at)
            SELECT id, addresses, ?, ?, ? FROM network_inventory
            WHERE id = ? AND addresses = ? AND present = 1
            ON CONFLICT(device_id) DO UPDATE SET addresses = excluded.addresses,
                hostname = excluded.hostname, source = excluded.source, checked_at = excluded.checked_at
        """, (hostname, source, timestamp(), device["id"], device["addresses"]))

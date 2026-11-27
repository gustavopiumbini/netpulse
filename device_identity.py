import asyncio
import csv
import io
import json
import logging
import os
import re
import socket
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic

import dns.asyncresolver
import dns.exception
import dns.flags
import dns.message
import dns.rdatatype
import dns.reversename

import inventory

VENDOR_FILE = Path(__file__).with_name(".vendor-cache") / "ieee.json"
VENDOR_REGISTRIES = (
    "https://standards-oui.ieee.org/oui/oui.csv",
    "https://standards-oui.ieee.org/oui28/mam.csv",
    "https://standards-oui.ieee.org/oui36/oui36.csv",
)
MDNS_ADDRESS = ("224.0.0.251", 5353)
LOOKUP_TIMEOUT = 1.25
CACHE_TIME = timedelta(minutes=15)
LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
LOG = logging.getLogger(__name__)


def load_vendors():
    try:
        return json.loads(VENDOR_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def vendor_for(mac, vendors):
    compact = mac.replace(":", "").upper()
    if int(compact[:2], 16) & 3:
        return None
    return next((vendors[compact[:width]] for width in (9, 7, 6) if compact[:width] in vendors), None)


def update_vendors():
    entries = {}
    for url in VENDOR_REGISTRIES:
        download = subprocess.run(
            ["curl.exe" if os.name == "nt" else "curl", "--fail", "--silent", "--show-error",
             "--location", "--proto", "=https", "--max-time", "25", url],
            check=True, stdout=subprocess.PIPE,
        )
        reader = csv.DictReader(io.StringIO(download.stdout.decode("utf-8-sig")))
        if not {"Assignment", "Organization Name"}.issubset(reader.fieldnames or ()):
            raise ValueError(f"Formato inesperado do registro IEEE: {url}")
        entries.update((row["Assignment"].strip().upper(), row["Organization Name"].strip()) for row in reader)
    VENDOR_FILE.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=VENDOR_FILE.parent, delete=False) as output:
        temporary = Path(output.name)
        json.dump(entries, output, ensure_ascii=False, separators=(",", ":"))
    try:
        os.replace(temporary, VENDOR_FILE)
    finally:
        temporary.unlink(missing_ok=True)
    return len(entries)


def hostname(target):
    text = target.to_text(omit_final_dot=True)
    if text and len(text) <= 253 and all(LABEL.fullmatch(label) for label in text.split(".")):
        return text
    return None


async def reverse_dns(address):
    try:
        records = await dns.asyncresolver.resolve_address(address, lifetime=LOOKUP_TIMEOUT)
    except (dns.exception.DNSException, OSError):
        return None
    return next((name for record in records if (name := hostname(record.target))), None)


def reverse_mdns(address, source):
    question = dns.reversename.from_address(address)
    query = dns.message.make_query(question, "PTR", flags=0)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((source, 0))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(source))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.sendto(query.to_wire(), MDNS_ADDRESS)
            deadline = monotonic() + LOOKUP_TIMEOUT
            while (remaining := deadline - monotonic()) > 0:
                sock.settimeout(remaining)
                payload, sender = sock.recvfrom(4096)
                if sender != (address, MDNS_ADDRESS[1]):
                    continue
                try:
                    reply = dns.message.from_wire(payload)
                except dns.exception.DNSException:
                    continue
                if not reply.flags & dns.flags.QR or not query.is_response(reply):
                    continue
                for record_set in reply.answer:
                    if record_set.name == question and record_set.rdtype == dns.rdatatype.PTR:
                        return next((name for record in record_set if (name := hostname(record.target))), None)
    except OSError:
        return None
    return None


class IdentityLookup:
    def __init__(self):
        self.tasks = {}
        self.concurrency = asyncio.Semaphore(12)
        self.vendors = load_vendors()

    def queue(self, key, source, replace=False):
        current = self.tasks.get(key)
        if current and not current.done():
            if not replace:
                return
            current.cancel()
            self.tasks.pop(key)
        cutoff = (datetime.now(timezone.utc) - CACHE_TIME).isoformat(timespec="milliseconds")
        targets = inventory.identity_targets(key, cutoff)
        if targets:
            task = asyncio.create_task(self.resolve_targets(source, targets))
            self.tasks[key] = task
            task.add_done_callback(lambda done: self.finish(key, done))

    def finish(self, key, task):
        if self.tasks.get(key) is task:
            self.tasks.pop(key)
        if not task.cancelled() and task.exception() is not None:
            error = task.exception()
            LOG.error("Falha ao identificar aparelhos", exc_info=(type(error), error, error.__traceback__))

    async def resolve_targets(self, source, targets):
        async def resolve(device):
            async with self.concurrency:
                name, method = None, None
                # Multiple addresses may share a MAC. Try each observed address for a name.
                for address in json.loads(device["addresses"]):
                    name = await reverse_dns(address)
                    if name:
                        method = "DNS"
                        break
                    name = await asyncio.to_thread(reverse_mdns, address, source)
                    if name:
                        method = "mDNS"
                        break
                inventory.save_identity(device, name, method)

        await asyncio.gather(*(resolve(device) for device in targets))

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def snapshot(self, key):
        result = inventory.snapshot(key)
        for device in result["devices"]:
            device["vendor"] = vendor_for(device["mac"], self.vendors)
        result["identity_pending"] = key in self.tasks
        result["vendor_registry_available"] = bool(self.vendors)
        return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Cadastro local de fabricantes do IEEE")
    parser.add_argument("--update-vendors", action="store_true", required=True)
    parser.parse_args()
    print(f"{update_vendors()} prefixos IEEE salvos.")

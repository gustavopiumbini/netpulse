import ipaddress
import json
import os
import re
import sys
import time

from checks import run_command
from storage import timestamp

MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", re.I)
WINDOWS_NEIGHBORS = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
Get-NetNeighbor -AddressFamily IPv4 |
    Select-Object IPAddress, LinkLayerAddress, InterfaceAlias, @{Name='State';Expression={$_.State.ToString()}} |
    ConvertTo-Json -Compress
"""
OPENWRT_CLIENTS = """
if [ -r /tmp/dhcp.leases ]; then
    printf 'LEASES\\n'
    cat /tmp/dhcp.leases
fi
printf 'WIFI\\n'
for interface in $(ubus list 'hostapd.*'); do
    ubus call "$interface" get_clients
done
"""


def mac_address(value):
    normalized = (value or "").lower().replace("-", ":")
    if MAC.fullmatch(normalized) and int(normalized[:2], 16) & 1 == 0 and normalized != "00:00:00:00:00:00":
        return normalized
    return None


def ipv4(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ValueError, TypeError):
        return None
    if address.is_multicast or address.is_unspecified or address.is_loopback:
        return None
    return str(address)


def decode_neighbors(output):
    data = json.loads(output) if output.strip() else []
    rows = [data] if isinstance(data, dict) else data or []
    devices = []
    for row in rows:
        address, mac = ipv4(row["IPAddress"]), mac_address(row["LinkLayerAddress"])
        state = row["State"]
        if address and mac and state not in ("Unreachable", "Incomplete", "Permanent"):
            devices.append({
                "address": address, "mac": mac, "name": None, "interface": row["InterfaceAlias"],
                "state": "reachable" if state == "Reachable" else "cached",
            })
    return devices


def decode_openwrt(output):
    leases, marker, associations = output.partition("WIFI\n")
    if not marker:
        raise ValueError("Resposta OpenWrt inválida.")
    devices = {}
    for line in leases.splitlines():
        fields = line.split()
        if len(fields) < 4 or not fields[0].isdigit():
            continue
        expires, mac, address, name, *_ = fields
        mac, address = mac_address(mac), ipv4(address)
        if mac and address and (expires == "0" or int(expires) > time.time()):
            devices[mac] = {
                "address": address, "mac": mac, "name": None if name == "*" else name,
                "state": "lease",
            }

    decoder = json.JSONDecoder()
    while associations.strip():
        payload, end = decoder.raw_decode(associations.lstrip())
        associations = associations.lstrip()[end:]
        for value, info in payload.get("clients", {}).items():
            mac = mac_address(value)
            if mac and info.get("assoc") and info.get("authorized"):
                device = devices.setdefault(mac, {"mac": mac, "name": None, "address": None})
                device["state"] = "associated"
    return list(devices.values())


async def sources():
    results = []
    if sys.platform == "win32":
        results.extend((("local", "Descoberta local (ARP)"), ("windows", "Vizinhos do Windows")))
    if os.environ.get("NETPULSE_OPENWRT_SSH"):
        results.append(("openwrt", "Roteador OpenWrt"))
    return [{"id": key, "label": label} for key, label in results]


async def discover(source):
    if source == "windows" and sys.platform == "win32":
        code, output = await run_command(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_NEIGHBORS,
            timeout=10,
        )
        parser = decode_neighbors
    elif source == "openwrt":
        alias = os.environ.get("NETPULSE_OPENWRT_SSH", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", alias):
            raise ValueError("Configure um alias SSH válido para o OpenWrt.")
        code, output = await run_command(
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=4", "--", alias, OPENWRT_CLIENTS, timeout=10,
        )
        parser = decode_openwrt
    else:
        raise ValueError("Fonte de dispositivos indisponível.")
    if code != 0:
        raise OSError("A consulta de dispositivos falhou.")
    data = parser(output.decode("utf-8", errors="replace").replace("\r\n", "\n"))
    return {"devices": data, "updated_at": timestamp()}

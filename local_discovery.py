import asyncio
import ctypes
import ipaddress
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from checks import run_command
from discovery import mac_address
from storage import timestamp

PRIVATE_NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
ARP_WORKERS = 64
ADAPTER_ADDRESSES = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$addresses = @(foreach ($adapter in Get-NetAdapter -Physical | Where-Object Status -eq 'Up') {
    foreach ($ip in Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue) {
        [pscustomobject]@{index=$adapter.ifIndex; name=$adapter.Name; address=$ip.IPAddress; prefix=$ip.PrefixLength}
    }
})
ConvertTo-Json -InputObject $addresses -Compress
"""


def decode_links(data):
    links = {}
    for row in data:
        interface = ipaddress.IPv4Interface((row["address"], row["prefix"]))
        if not any(interface.network.subnet_of(private) for private in PRIVATE_NETWORKS):
            continue
        network = interface.network
        if network.prefixlen < 24:
            network = ipaddress.IPv4Network((interface.ip, 24), strict=False)
        key = f'{row["index"]}-{interface.ip}'
        links[key] = {
            "id": key, "interface": row["name"], "address": str(interface.ip),
            "subnet": str(network), "partial": network != interface.network,
            "local_subnet": str(interface.network),
        }
    return sorted(links.values(), key=lambda item: item["interface"].casefold())


async def links():
    if sys.platform != "win32":
        return []
    code, output = await run_command(
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ADAPTER_ADDRESSES, timeout=15,
    )
    if code:
        raise OSError("Não foi possível consultar os adaptadores locais.")
    return decode_links(json.loads(output.decode("utf-8-sig")))


def resolve_subnet(link, local_addresses):
    from ctypes import wintypes

    send_arp = ctypes.WinDLL("iphlpapi").SendARP
    send_arp.argtypes = (
        wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG),
    )
    send_arp.restype = wintypes.DWORD
    source = int.from_bytes(ipaddress.IPv4Address(link["address"]).packed, "little")

    def resolve(address):
        buffer = (wintypes.ULONG * 2)()
        size = wintypes.ULONG(ctypes.sizeof(buffer))
        destination = int.from_bytes(address.packed, "little")
        error = send_arp(destination, source, buffer, ctypes.byref(size))
        if error == 67:  # ERROR_BAD_NET_NAME: no ARP response.
            return None
        if error:
            raise ctypes.WinError(error)
        if size.value != 6:
            return None
        mac = mac_address(ctypes.string_at(buffer, size.value).hex(":"))
        if mac:
            return {"address": str(address), "mac": mac, "name": None, "interface": link["interface"], "state": "resolved"}
        return None

    subnet = ipaddress.IPv4Network(link["subnet"])
    targets = [address for address in subnet.hosts() if str(address) not in local_addresses]
    # Unused addresses wait for Windows' ARP timeout. Keep more requests in flight
    # while preserving the same subnet and limiting concurrent work.
    with ThreadPoolExecutor(max_workers=ARP_WORKERS) as workers:
        devices = [device for device in workers.map(resolve, targets) if device]
    return {"devices": devices, "updated_at": timestamp(), "subnet": link["subnet"]}


async def scan(link, available):
    return await asyncio.to_thread(resolve_subnet, link, {item["address"] for item in available})

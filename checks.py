import asyncio
import locale
import re
import socket
import sys
from contextlib import suppress
from statistics import mean

PING_ATTEMPTS = 3
TIMEOUT = 2
REPLY_TIME = re.compile(r"\b(?:time|tempo)\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms", re.I)


async def run_command(*args, timeout):
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        data, _ = await asyncio.wait_for(process.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    return process.returncode, data


def ping_metrics(output):
    samples = [
        float(value.replace(",", ".")) / (2 if operator == "<" else 1)
        for operator, value in REPLY_TIME.findall(output)[:PING_ATTEMPTS]
    ]
    received = len(samples)
    return {
        "icmp": "online" if received == PING_ATTEMPTS else "partial" if received else "offline",
        "latency_ms": round(mean(samples), 2) if samples else None,
        "loss_pct": round((PING_ATTEMPTS - received) / PING_ATTEMPTS * 100, 1),
    }


async def check_ping(address):
    version = "-6" if ":" in address else "-4"
    if sys.platform == "win32":
        command = ("ping.exe", version, "-n", str(PING_ATTEMPTS), "-w", str(TIMEOUT * 1000))
    else:
        command = ("ping", version, "-n", "-c", str(PING_ATTEMPTS), "-W", str(TIMEOUT))
    try:
        code, data = await run_command(*command, address, timeout=10)
        if code not in (0, 1):
            raise OSError("O ping retornou um erro.")
    except (OSError, TimeoutError, NotImplementedError):
        return {"icmp": "error", "latency_ms": None, "loss_pct": None}
    return ping_metrics(data.decode(locale.getpreferredencoding(False), errors="replace"))


async def check_tcp(address, port):
    if port is None:
        return None
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), TIMEOUT)
    except (OSError, TimeoutError):
        return "offline"
    writer.close()
    with suppress(OSError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), TIMEOUT)
    return "online"


async def check_host(host):
    loop = asyncio.get_running_loop()
    try:
        candidates = await asyncio.wait_for(
            loop.getaddrinfo(host["address"], None, type=socket.SOCK_STREAM), TIMEOUT
        )
        preferred = next((candidate for candidate in candidates if candidate[0] == socket.AF_INET), candidates[0])
        address = preferred[4][0]
    except (OSError, TimeoutError, IndexError):
        return {
            "icmp": "error", "latency_ms": None, "loss_pct": None,
            "tcp": "error" if host["port"] is not None else None,
            "detail": "Falha ao resolver o endereço.",
        }

    ping, tcp = await asyncio.gather(check_ping(address), check_tcp(address, host["port"]))
    detail = "Não foi possível executar o ping." if ping["icmp"] == "error" else None
    return {**ping, "tcp": tcp, "detail": detail}

import asyncio
import csv
import io
import ipaddress
import re
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

import discovery
from device_identity import IdentityLookup
import inventory
import local_discovery
import storage
from checks import check_host

INTERVAL = 60
MAX_HOSTS = 50
DIST = Path(__file__).parent / "frontend" / "dist"
DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class HostName(BaseModel):
    name: str = Field(max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        if not value.strip():
            raise ValueError("Informe o nome do host.")
        return value.strip()


class HostInput(HostName):
    address: str = Field(max_length=254)
    port: int | None = Field(default=None, ge=1, le=65535)

    @field_validator("address")
    @classmethod
    def validate_address(cls, value):
        text = value.strip().lower()
        try:
            if "%" not in text:
                return str(ipaddress.ip_address(text))
        except ValueError:
            pass
        try:
            domain = text.removesuffix(".").encode("idna").decode("ascii")
        except UnicodeError:
            domain = ""
        if not domain or len(domain) > 253 or not all(DOMAIN_LABEL.fullmatch(label) for label in domain.split(".")):
            raise ValueError("Informe um IP ou domínio sem URL ou porta.")
        return domain


class DeviceAlias(BaseModel):
    alias: str = Field(max_length=64)


class DeviceRecognition(BaseModel):
    recognized: bool


class Monitor:
    def __init__(self):
        self.semaphore = asyncio.Semaphore(8)
        self.active = set()
        self.tasks = set()

    def queue(self, host):
        if host["id"] in self.active:
            return False
        self.active.add(host["id"])
        task = asyncio.create_task(self.measure(host))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return True

    async def measure(self, host):
        try:
            async with self.semaphore:
                result = await check_host(host)
                storage.save_check(host["id"], result)
        finally:
            self.active.discard(host["id"])

    async def periodic(self):
        while True:
            for host in storage.hosts():
                self.queue(host)
            await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app):
    storage.initialize()
    inventory.initialize()
    app.state.monitor = Monitor()
    app.state.discovery_lock = asyncio.Lock()
    app.state.device_identity = IdentityLookup()
    scheduler = asyncio.create_task(app.state.monitor.periodic())
    try:
        yield
    finally:
        await app.state.device_identity.close()
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler
        tasks = list(app.state.monitor.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="NetPulse", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])


@app.middleware("http")
async def require_local_requests(request: Request, call_next):
    if request.method in ("POST", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Origem não autorizada."}, status_code=403)
    return await call_next(request)


@app.get("/api/hosts")
async def list_hosts(request: Request):
    return {
        "hosts": storage.dashboard(),
        "active": list(request.app.state.monitor.active),
        "interval": INTERVAL,
    }


@app.get("/api/alerts")
async def list_alerts():
    return {"alerts": storage.tcp_alerts(), "threshold": storage.TCP_ALERT_FAILURES}


@app.post("/api/hosts", status_code=201)
async def add_host(payload: HostInput, request: Request):
    host = payload.model_dump()
    try:
        with storage.connect() as db:
            if db.execute("SELECT count(*) FROM hosts").fetchone()[0] >= MAX_HOSTS:
                raise HTTPException(409, f"O painel comporta até {MAX_HOSTS} hosts.")
            result = db.execute(
                "INSERT INTO hosts(name, address, port) VALUES (:name, :address, :port)", host
            )
            host["id"] = result.lastrowid
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Este endereço e porta já estão no monitoramento.") from exc
    request.app.state.monitor.queue(host)
    return host


@app.delete("/api/hosts/{host_id}", status_code=204)
async def remove_host(host_id: int):
    with storage.connect() as db:
        if not db.execute("DELETE FROM hosts WHERE id = ?", (host_id,)).rowcount:
            raise HTTPException(404, "Host não encontrado.")


@app.patch("/api/hosts/{host_id}", status_code=204)
async def rename_host(host_id: int, payload: HostName):
    with storage.connect() as db:
        updated = db.execute("UPDATE hosts SET name = ? WHERE id = ?", (payload.name, host_id))
        if not updated.rowcount:
            raise HTTPException(404, "Host não encontrado.")


@app.post("/api/hosts/{host_id}/checks", status_code=202)
async def check_one(host_id: int, request: Request):
    with storage.connect() as db:
        host = db.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)).fetchone()
    if host is None:
        raise HTTPException(404, "Host não encontrado.")
    return {"queued": int(request.app.state.monitor.queue(dict(host)))}


@app.post("/api/checks", status_code=202)
async def start_checks(request: Request):
    monitor = request.app.state.monitor
    return {"queued": sum(monitor.queue(host) for host in storage.hosts())}


@app.get("/api/hosts/{host_id}/history")
async def host_history(host_id: int, hours: Literal["1", "6", "24"] = "1"):
    result = storage.history(host_id, int(hours))
    if result is None:
        raise HTTPException(404, "Host não encontrado.")
    return result


@app.get("/api/hosts/{host_id}/history.csv")
async def export_history(host_id: int, hours: Literal["1", "6", "24"] = "1"):
    window = storage.checks_in_window(host_id, int(hours))
    if window is None:
        raise HTTPException(404, "Host não encontrado.")
    _, _, rows = window
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(("data_utc", "icmp", "tcp", "latencia_ms", "perda_pct"))
    for row in rows:
        writer.writerow([
            row["checked_at"], row["icmp"], row["tcp"],
            *[str(row[key]).replace(".", ",") if row[key] is not None else "" for key in ("latency_ms", "loss_pct")],
        ])
    return Response(
        output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="netpulse-host-{host_id}-{hours}h.csv"'},
    )


@app.get("/api/discovery/sources")
async def device_sources():
    return await discovery.sources()


@app.get("/api/discovery/local/networks")
async def local_networks():
    try:
        return [{**link, "inventory_key": inventory.network_key(link)} for link in await local_discovery.links()]
    except (OSError, ValueError, TimeoutError) as exc:
        raise HTTPException(503, "Não foi possível identificar as interfaces de rede.") from exc


async def select_local_network(network_id):
    networks = await local_networks()
    network = next((item for item in networks if item["id"] == network_id), None)
    if network is None:
        raise HTTPException(404, "Rede local indisponível. Atualize as interfaces e tente novamente.")
    return network, networks


@app.get("/api/discovery/local/networks/{network_id}/inventory")
async def local_inventory(network_id: str, request: Request):
    network, _ = await select_local_network(network_id)
    key = network["inventory_key"]
    identity = request.app.state.device_identity
    identity.queue(key, network["address"])
    return identity.snapshot(key)


@app.get("/api/discovery/local/inventory")
async def local_inventory_snapshot(request: Request, key: str = Query(max_length=80)):
    return request.app.state.device_identity.snapshot(key)


@app.patch("/api/discovery/local/devices/{device_id}", status_code=204)
async def rename_device(device_id: int, payload: DeviceAlias):
    if not inventory.set_alias(device_id, payload.alias.strip() or None):
        raise HTTPException(404, "Dispositivo não encontrado.")


@app.patch("/api/discovery/local/devices/{device_id}/recognition", status_code=204)
async def recognize_device(device_id: int, payload: DeviceRecognition):
    if not inventory.set_recognized(device_id, payload.recognized):
        raise HTTPException(404, "Dispositivo não encontrado.")


@app.post("/api/discovery/local/networks/{network_id}/scan")
async def scan_local_network(network_id: str, request: Request):
    lock = request.app.state.discovery_lock
    if lock.locked():
        raise HTTPException(409, "Já há uma descoberta de rede em andamento.")
    async with lock:
        network, networks = await select_local_network(network_id)
        try:
            result = await local_discovery.scan(network, networks)
        except OSError as exc:
            raise HTTPException(503, "A resolução ARP falhou. Verifique a conexão e tente novamente.") from exc
        key = network["inventory_key"]
        inventory.record_scan(key, result["devices"], result["updated_at"])
        identity = request.app.state.device_identity
        identity.queue(key, network["address"], replace=True)
        return {**result, "inventory": identity.snapshot(key)}


@app.get("/api/discovery/{source}")
async def network_devices(source: Literal["windows", "openwrt"]):
    try:
        return await discovery.discover(source)
    except (OSError, TimeoutError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Não foi possível consultar esta fonte. Confira a configuração e tente novamente.") from exc


if DIST.is_dir():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
else:
    @app.get("/")
    async def missing_frontend():
        return HTMLResponse("Compile o frontend com npm run build e reinicie o NetPulse.", status_code=503)

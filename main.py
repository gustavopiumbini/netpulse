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
import automation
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


class ScanPreferences(BaseModel):
    enabled: bool
    minutes: int = Field(ge=1, le=60)


class NotificationPreferences(BaseModel):
    enabled: bool


class Monitor:
    def __init__(self, notifications):
        self.notifications = notifications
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
                change = storage.save_check(host["id"], result)
                if change:
                    self.notifications.publish(
                        "Serviço TCP indisponível" if change == "opened" else "Serviço TCP recuperado",
                        f'{host["name"]} · {host["address"]}:{host["port"]}',
                    )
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
    automation.initialize()
    app.state.notifications = automation.Notifications()
    app.state.monitor = Monitor(app.state.notifications)
    app.state.device_identity = IdentityLookup()
    app.state.scans = automation.ScanCoordinator(app.state.device_identity, app.state.notifications)
    scheduler = asyncio.create_task(app.state.monitor.periodic())
    discovery_scheduler = asyncio.create_task(app.state.scans.periodic())
    notification_worker = asyncio.create_task(app.state.notifications.worker())
    try:
        yield
    finally:
        discovery_scheduler.cancel()
        notification_worker.cancel()
        await asyncio.gather(discovery_scheduler, notification_worker, return_exceptions=True)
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


@app.get("/api/settings/notifications")
async def notification_settings(request: Request):
    return request.app.state.notifications.state()


@app.patch("/api/settings/notifications")
async def change_notification_settings(payload: NotificationPreferences, request: Request):
    if payload.enabled and not automation.notification_supported():
        raise HTTPException(409, "As notificações nativas não estão disponíveis neste computador.")
    automation.set_notifications(payload.enabled)
    return request.app.state.notifications.state()


@app.post("/api/settings/notifications/test")
async def test_notification(request: Request):
    if not automation.notification_supported():
        raise HTTPException(409, "As notificações nativas não estão disponíveis neste computador.")
    service = request.app.state.notifications
    if not await service.send("NetPulse · Notificação de teste", "As notificações do monitor estão funcionando."):
        raise HTTPException(503, service.last_error)
    return {"sent": True}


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
    return await local_inventory_snapshot(request, key)


@app.get("/api/discovery/local/inventory")
async def local_inventory_snapshot(request: Request, key: str = Query(max_length=80)):
    return {
        **request.app.state.device_identity.snapshot(key),
        "scan_schedule": request.app.state.scans.state(key),
    }


@app.patch("/api/discovery/local/devices/{device_id}", status_code=204)
async def rename_device(device_id: int, payload: DeviceAlias):
    if not inventory.set_alias(device_id, payload.alias.strip() or None):
        raise HTTPException(404, "Dispositivo não encontrado.")


@app.patch("/api/discovery/local/devices/{device_id}/recognition", status_code=204)
async def recognize_device(device_id: int, payload: DeviceRecognition):
    if not inventory.set_recognized(device_id, payload.recognized):
        raise HTTPException(404, "Dispositivo não encontrado.")


@app.get("/api/discovery/local/schedules")
async def schedules(request: Request):
    return request.app.state.scans.schedules()


@app.patch("/api/discovery/local/schedules/{network_id}")
async def configure_schedule(network_id: str, payload: ScanPreferences, request: Request):
    network, _ = await select_local_network(network_id)
    key = network["inventory_key"]
    automation.set_scan_preferences(key, payload.enabled, payload.minutes)
    return request.app.state.scans.state(key)


@app.post("/api/discovery/local/schedules/pause")
async def pause_schedule(request: Request, key: str = Query(max_length=80)):
    preferences = automation.scan_preferences(key)
    if preferences["enabled"]:
        automation.set_scan_preferences(key, False, preferences["minutes"])
    return request.app.state.scans.state(key)


@app.post("/api/discovery/local/networks/{network_id}/scan")
async def scan_local_network(network_id: str, request: Request):
    try:
        result = await request.app.state.scans.scan(network_id=network_id)
    except automation.ScanBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except automation.NetworkUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    except (OSError, TimeoutError, ValueError) as exc:
        raise HTTPException(503, "A resolução ARP falhou. Verifique a conexão e tente novamente.") from exc
    return {**result, "inventory": await local_inventory_snapshot(request, result["network_key"])}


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

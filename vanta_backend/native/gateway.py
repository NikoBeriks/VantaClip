"""Loopback only. Signed IPC and one-use desktop bootstrap are disjoint from tools."""
import asyncio
import secrets
import time

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from . import bridge
from .service import Policy, Service
from .contract import Fault


class Gateway:
    def __init__(self, api, port, server, persistent=False):
        self.api = api
        self.service = Service(api)
        self.port = port
        self.server = server
        self.persistent = persistent
        self.key = secrets.token_bytes(32)
        self.cookie = secrets.token_hex(32)
        self.tickets = {}
        self.nonces = {}
        self.desktop = {}
        self.legacy_queue = []
        self.last = time.monotonic()
        self.pending = 0
        self.users = 0
        self.maintenance = False

    async def idle(self):
        while True:
            await asyncio.sleep(10)
            now = time.monotonic()
            self.desktop = {k: v for k, v in self.desktop.items() if now - v < 60}
            if not self.desktop and not self.persistent:
                self.api.monitor_service.stop()
            if self.users or self.pending or self.desktop or self.service.session_list() or self.api._EXECUTOR.busy():
                self.last = now
            if not self.persistent and now-self.last > 90:
                self.server.should_exit = True
                return

    async def receive(self, request):
        if request.headers.get("origin") or request.headers.get("content-type") != "application/octet-stream":
            return Response(status_code=403)
        try:
            if not 32 < int(request.headers.get("content-length", 0)) <= bridge.LIMIT:
                return Response(status_code=413)
            msg = bridge.unpack(await request.body(), self.key)
            now = time.time()
            self.nonces = {n: t for n, t in self.nonces.items() if now-t < 70}
            nonce = msg["nonce"]
            if abs(now-msg["ts"]) > 30 or nonce in self.nonces:
                return Response(status_code=403)
            self.nonces[nonce] = now
            op = msg["op"]
            self.last = time.monotonic()
            if self.maintenance and op not in ("ping","keep","leave"):
                return Response(status_code=409)
            if op == "ping":
                result = bridge.status(self.port)
                result["ready"] = not (self.maintenance or getattr(self.server, "should_exit", False))
            elif op == "window":
                self.tickets = {k: v for k, v in self.tickets.items() if v > now}
                ticket = secrets.token_urlsafe(32)
                self.tickets[ticket] = now + 30
                self.desktop[msg["session"]] = self.last
                if not getattr(self.api,"QA_COPY",False):
                    self.api.monitor_service.start()
                while self.legacy_queue:
                    jid = self.legacy_queue.pop(0)
                    if self.api.store.get_job(jid)["status"] == "queued":
                        self.api._EXECUTOR.submit(self.api._run_pipeline_job, jid, None, None, True)
                result = {"ticket": ticket}
            elif op == "keep":
                attached = msg["session"] in self.desktop
                if attached:
                    self.desktop[msg["session"]] = self.last
                result = {"attached": attached}
            elif op == "leave":
                self.desktop.pop(msg["session"], None)
                result = {}
            elif op in ("session", "close", "tool"):
                result = await run_in_threadpool(self.service.handle, msg)
            else:
                return Response(status_code=403)
            return Response(bridge.pack(dict(nonce=nonce, result=result), self.key))
        except Exception:
            return Response(status_code=400)

    async def route(self, request, call_next):
        host = f"127.0.0.1:{self.port}"
        if request.headers.get("host") != host:
            return Response(status_code=403)
        # Admission happens on the broker event loop, before any await. The filesystem
        # transaction excludes desktop writers, active readers and signed tool calls.
        path = request.url.path
        exclusive = path == "/api/native/library/apply" and request.method == "POST"
        if self.maintenance and path == "/_native" and request.method == "POST":
            return await self.receive(request)
        if self.maintenance or (exclusive and (self.users or self.api._EXECUTOR.busy())):
            return Response("Библиотека занята. Завершите активные операции.", status_code=409)
        self.users += 1
        self.maintenance = exclusive
        try:
            return await self.dispatch(request, call_next, host, path)
        finally:
            self.users -= 1
            if exclusive:
                self.maintenance = False

    async def dispatch(self, request, call_next, host, path):
        if path == "/_native" and request.method == "POST":
            self.pending += 1
            try:
                return await self.receive(request)
            finally:
                self.pending -= 1
        if path.startswith("/_window/") and self.tickets.pop(path.removeprefix("/_window/"), 0) > time.time():
            response = RedirectResponse("/", headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
            response.set_cookie(f"vanta_{self.port}", self.cookie, httponly=True, samesite="strict")
            return response
        origin = request.headers.get("origin")
        if (origin and origin != "http://" + host or
                request.cookies.get(f"vanta_{self.port}") != self.cookie or
                request.headers.get("sec-fetch-site") == "cross-site"):
            return Response(status_code=403)
        if request.method not in ("GET", "HEAD") and origin != "http://" + host:
            return Response(status_code=403)
        self.last = time.monotonic()
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response


def install(app):
    @app.middleware("http")
    async def guard(request: Request, call_next):
        gateway = getattr(app.state, "gateway", None)
        if gateway is None:
            if request.url.path.startswith("/api/native"):
                return Response(status_code=403)
            return await call_next(request)
        return await gateway.route(request, call_next)

    @app.get("/api/native")
    def dashboard():
        return app.state.gateway.service.panel()

    @app.post("/api/native")
    def configure(policy: Policy, request: Request):
        if request.headers.get("x-vanta-local") != "settings":
            return Response(status_code=403)
        service = app.state.gateway.service
        try:
            service.configure(policy)
        except (Fault, OSError, ValueError):
            return Response(status_code=400)
        return service.panel()

    @app.post("/api/native/rotate-token/{client_id}")
    def rotate_token(client_id: str, request: Request):
        if request.headers.get("x-vanta-local") != "settings":
            return Response(status_code=403)
        service = app.state.gateway.service
        try:
            service.rotate_client_token(client_id)
        except (Fault, OSError, ValueError):
            return Response(status_code=400)
        return service.panel()


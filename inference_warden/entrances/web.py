"""The web server: passes chat traffic to the engine and answers ComfyUI's requests for the card."""

import logging

import aiohttp
from aiohttp import web

from inference_warden.coordinator.ports import EngineError
from inference_warden.coordinator.turns import TurnKeeper

log = logging.getLogger("inference_warden.web")
KEEPER = web.AppKey("keeper", TurnKeeper)
HTTP = web.AppKey("http", aiohttp.ClientSession)
ENGINE_URL = web.AppKey("engine_url", str)

NEEDS_CARD = {
    "/completion",
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/messages",
    "/v1/responses",
}
# These describe one connection, not the message, so they are never passed on.
PER_CONNECTION = {
    "connection", "content-length", "host", "keep-alive", "te", "trailer", "transfer-encoding",
    "upgrade",
}  # fmt: skip
MAX_BODY_BYTES = 512 * 1024 * 1024
# No total limit: a long answer can take many minutes. The engine handles its own hangs.
FORWARD_TIMEOUT = aiohttp.ClientTimeout(total=None, connect=5)


def _unavailable(error: Exception) -> web.Response:
    body = {"error": {"type": "server_error", "message": f"Inference Warden: {error}"}}
    return web.json_response(body, status=503, headers={"Retry-After": "15"})


async def images_turn(request: web.Request) -> web.Response:
    try:
        await request.app[KEEPER].images_turn()
    except EngineError as e:
        log.warning("ComfyUI was refused the card: %s", e)
        return _unavailable(e)
    return web.json_response({"granted": True})


async def status(request: web.Request) -> web.Response:
    keeper = request.app[KEEPER]
    return web.json_response(
        {
            "holder": keeper.holder,
            "replies_running": keeper.replies_running,
            "saved_conversation": keeper.sessions.pending,
        }
    )


async def forward(request: web.Request) -> web.StreamResponse:
    if request.method != "POST" or request.path not in NEEDS_CARD:
        return await _relay(request)
    body = await request.read()  # before queueing, so a waiting client is not mid-upload
    try:
        async with request.app[KEEPER].chat_turn():
            return await _relay(request, body)
    except EngineError as e:
        log.warning("A chat request could not run: %s", e)
        return _unavailable(e)


async def _relay(request: web.Request, body: bytes | None = None) -> web.StreamResponse:
    headers = {k: v for k, v in request.headers.items() if k.lower() not in PER_CONNECTION}
    data = await request.read() if body is None else body
    try:
        upstream = await request.app[HTTP].request(
            request.method,
            request.app[ENGINE_URL] + request.path_qs,
            headers=headers,
            data=data or None,
            timeout=FORWARD_TIMEOUT,
            allow_redirects=False,
        )
    except aiohttp.ClientError as e:
        log.warning("The engine could not be reached for %s: %r", request.path, e)
        return _unavailable(e)
    async with upstream:
        reply = web.StreamResponse(status=upstream.status)
        for name, value in upstream.headers.items():
            if name.lower() not in PER_CONNECTION:
                reply.headers.add(name, value)
        await reply.prepare(request)
        async for chunk in upstream.content.iter_any():
            await reply.write(chunk)
        await reply.write_eof()
        return reply


def build_app(keeper: TurnKeeper, http: aiohttp.ClientSession, engine_url: str) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY_BYTES)
    app[KEEPER] = keeper
    app[HTTP] = http
    app[ENGINE_URL] = engine_url.rstrip("/")
    app.router.add_post("/warden/images-turn", images_turn)
    app.router.add_get("/warden/status", status)
    app.router.add_route("*", "/{path:.*}", forward)
    return app

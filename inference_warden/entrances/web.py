"""The web server: passes chat traffic to its engine, and gives ComfyUI's jobs their turns."""

import asyncio
import logging
from collections.abc import Set

import aiohttp
from aiohttp import web

from inference_warden.config import Settings
from inference_warden.coordinator.ports import TurnRefusedError
from inference_warden.coordinator.turns import TurnKeeper
from inference_warden.entrances.nudges import (
    Asked,
    content_type,
    failed,
    read_request,
    still_waiting,
)

log = logging.getLogger("inference_warden.web")
KEEPER = web.AppKey("keeper", TurnKeeper)
SETTINGS = web.AppKey("settings", Settings)
HTTP = web.AppKey("http", aiohttp.ClientSession)
ENGINE = web.AppKey("engine", str)
ENGINE_URL = web.AppKey("engine_url", str)
CLOSING = web.AppKey("closing", asyncio.Event)

# Requests that make an engine use the card, in any of the engines' own dialects.
NEEDS_CARD = {
    "/api/chat",
    "/api/embed",
    "/api/embeddings",
    "/api/generate",
    "/completion",
    "/completions",
    "/embedding",
    "/embeddings",
    "/infill",
    "/models/load",
    "/v1/embeddings",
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
HTTP_ERROR = 400
# A job that gets the card sooner than this is never told to wait.
AT_ONCE_S = 1.0


def _unavailable(error: object) -> web.Response:
    body = {"error": {"type": "server_error", "message": f"Inference Warden: {error}"}}
    return web.json_response(body, status=503, headers={"Retry-After": "15"})


async def comfyui_turn(request: web.Request) -> web.StreamResponse:
    """The job has the card from "granted" until the add-on closes this connection."""
    reply = web.StreamResponse()
    await reply.prepare(request)
    limit = request.app[SETTINGS].streamed_wait_s
    try:
        async with request.app[KEEPER].line_up("comfyui", limit) as place:
            if not await place.wait(AT_ONCE_S):
                await reply.write(b"wait\n")
                await place.wait()
            await reply.write(b"granted\n")
            await request.app[CLOSING].wait()
    except TurnRefusedError as e:
        log.warning("An image job was refused the card: %s", e)
        await reply.write(f"refused {e}\n".encode())
    return reply


async def old_addon(_: web.Request) -> web.Response:
    return _unavailable('the ComfyUI add-on is out of date. Run "inference-warden setup" again, '
                        "then restart ComfyUI")  # fmt: skip


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app[KEEPER].status())


async def forward(request: web.Request) -> web.StreamResponse:
    body = await request.read()  # before lining up, so a waiting client is not mid-upload
    if request.method != "POST" or request.path not in NEEDS_CARD:
        return await _relay(request, body)
    asked = read_request(request.path, body)
    settings = request.app[SETTINGS]
    limit = settings.streamed_wait_s if asked.streamed else settings.wait_s
    try:
        async with request.app[KEEPER].line_up(request.app[ENGINE], limit, asked.model) as place:
            if await place.wait(settings.nudge_every_s if asked.streamed else None):
                return await _relay(request, body)
            reply = web.StreamResponse(headers={"Content-Type": content_type(asked)})
            await reply.prepare(request)
            try:
                await reply.write(still_waiting(asked))
                while not await place.wait(settings.nudge_every_s):
                    await reply.write(still_waiting(asked))
                await _relay_into(reply, request, body, asked)
            except TurnRefusedError as e:  # too late for an error status: the reply has begun
                log.warning("A chat request could not run: %s", e)
                await reply.write(failed(asked, str(e)))
            return reply
    except TurnRefusedError as e:
        log.warning("A chat request could not run: %s", e)
        return _unavailable(e)


def _send(
    request: web.Request, body: bytes, dropped: Set[str] = PER_CONNECTION
) -> aiohttp.client._RequestContextManager:
    return request.app[HTTP].request(
        request.method,
        request.app[ENGINE_URL] + request.path_qs,
        headers={k: v for k, v in request.headers.items() if k.lower() not in dropped},
        data=body or None,
        timeout=FORWARD_TIMEOUT,
        allow_redirects=False,
        skip_auto_headers={"Accept-Encoding"},
    )


async def _relay(request: web.Request, body: bytes) -> web.StreamResponse:
    try:
        upstream = await _send(request, body)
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


async def _relay_into(
    reply: web.StreamResponse, request: web.Request, body: bytes, asked: Asked
) -> None:
    """Pass the engine's reply on after nudges, when only the body can still be sent."""
    try:
        # Without this header the reply comes uncompressed, like the nudges before it.
        async with _send(request, body, PER_CONNECTION | {"accept-encoding"}) as upstream:
            if upstream.status >= HTTP_ERROR:
                reason = await upstream.text()
                raise TurnRefusedError(f"the engine answered {upstream.status}: {reason}")
            async for chunk in upstream.content.iter_any():
                await reply.write(chunk)
    except aiohttp.ClientError as e:
        raise TurnRefusedError(f"the engine stopped answering: {e!r}") from e


async def _close(app: web.Application) -> None:
    app[CLOSING].set()


def build_app(
    keeper: TurnKeeper, http: aiohttp.ClientSession, settings: Settings, engine: str, url: str
) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY_BYTES)
    app[KEEPER] = keeper
    app[HTTP] = http
    app[SETTINGS] = settings
    app[ENGINE] = engine
    app[ENGINE_URL] = url.rstrip("/")
    app[CLOSING] = asyncio.Event()
    app.on_shutdown.append(_close)
    app.router.add_post("/warden/turns/comfyui", comfyui_turn)
    app.router.add_post("/warden/images-turn", old_addon)
    app.router.add_get("/warden/status", status)
    app.router.add_route("*", "/{path:.*}", forward)
    return app

"""Installs the background service and the ComfyUI add-on."""

import shutil
import subprocess  # nosec B404
import sys
import time
import urllib.request
from pathlib import Path

from inference_warden.config import Settings
from inference_warden.engines.machine import Machine

SERVICE = "inference-warden.service"
ADDON = "inference_warden"
ADDON_SOURCE = Path(__file__).parents[1] / "comfy_addon"
START_TIMEOUT_S = 15
UNIT = """\
[Unit]
Description=Inference Warden: gives the graphics card to one AI engine at a time

[Service]
ExecStart="{python}" -m inference_warden serve
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
"""
NEXT_STEPS = """\
Inference Warden is running.

Three steps are left:
  1. Let your chat engine save chats, then restart it:
       Strata: add "slot_save_path": "{session_dir}" to its run config
       llama.cpp: start llama-server with --slot-save-path {session_dir}
                  --models-dir FOLDER --models-max 1
       Ollama: nothing to do; it cannot save chats
  2. Restart ComfyUI.
  3. In your chat app, change the engine's address to:
       Strata: {strata}/v1
       Ollama: {ollama}
       llama.cpp: {llamacpp}/v1"""


class SetupError(RuntimeError):
    """Something the user has to fix; the message says what."""


def _unit_path() -> Path:
    return Path.home() / ".config/systemd/user" / SERVICE


def _systemctl(*args: str) -> None:
    program = shutil.which("systemctl")
    if program is None:
        raise SetupError("this needs a Linux PC with systemd, and systemctl was not found")
    done = subprocess.run(  # nosec B603
        [program, "--user", *args], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise SetupError(f"systemctl {' '.join(args)} failed: {done.stderr.strip()}")


def _addon_path(comfyui: Path) -> Path:
    nodes = comfyui.expanduser().resolve() / "custom_nodes"
    if not nodes.is_dir():
        raise SetupError(f"{comfyui} is not a ComfyUI folder: it has no custom_nodes folder")
    return nodes / ADDON


def _remove_addon(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif (path / "gate.py").exists():
        shutil.rmtree(path)
    elif path.exists():
        raise SetupError(f"{path} was not made by Inference Warden, so it was left alone")


def setup(comfyui: Path, settings: Settings) -> str:
    try:
        Machine().read()
    except (OSError, ValueError) as e:
        raise SetupError(f"this PC is not supported: {e}") from e
    addon = _addon_path(comfyui)
    _remove_addon(addon)
    shutil.copytree(ADDON_SOURCE, addon, ignore=shutil.ignore_patterns("__pycache__"))
    (addon / "address.txt").write_text(settings.address + "\n")

    unit = _unit_path()
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(UNIT.format(python=sys.executable.replace("%", "%%")))
    _systemctl("daemon-reload")
    _systemctl("enable", SERVICE)
    _systemctl("restart", SERVICE)
    _wait_until_running(settings)
    return NEXT_STEPS.format(
        session_dir=settings.session_dir,
        strata=settings.address,
        ollama=f"http://{settings.host}:{settings.ollama_port}",
        llamacpp=f"http://{settings.host}:{settings.llamacpp_port}",
    )


def uninstall(comfyui: Path) -> str:
    _remove_addon(_addon_path(comfyui))
    if _unit_path().exists():
        _systemctl("disable", "--now", SERVICE)
        _unit_path().unlink()
        _systemctl("daemon-reload")
    return (
        "Inference Warden is stopped and removed from ComfyUI.\n"
        "Restart ComfyUI, and point your chat app back at Strata."
    )


def status(settings: Settings) -> str:
    try:
        with urllib.request.urlopen(  # nosec B310
            settings.address + "/warden/status", timeout=5
        ) as reply:
            return str(reply.read().decode())
    except OSError as e:
        raise SetupError(
            f"the warden is not answering at {settings.address} ({e}). "
            f"Its log: journalctl --user -u {SERVICE}"
        ) from e


def _wait_until_running(settings: Settings) -> None:
    deadline = time.monotonic() + START_TIMEOUT_S
    while True:
        try:
            status(settings)
            return
        except SetupError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.25)

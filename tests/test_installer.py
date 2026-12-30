"""Installing and removing, with a pretend home folder and systemctl."""

import sys
from pathlib import Path

import pytest

from inference_warden import __main__ as cli
from inference_warden.app import installer
from inference_warden.config import Settings


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A PC with a supported card, a ComfyUI folder and a systemctl that records its calls."""
    calls = tmp_path / "systemctl.log"
    program = tmp_path / "bin" / "systemctl"
    program.parent.mkdir()
    program.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}:/usr/bin:/bin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(installer.Machine, "read", lambda self: None)
    monkeypatch.setattr(installer, "_wait_until_running", lambda settings: None)
    (tmp_path / "ComfyUI" / "custom_nodes").mkdir(parents=True)
    return tmp_path


def settings(**changes):
    return Settings(_env_file=None, **changes)


def test_setup_then_uninstall(pc):
    comfyui = pc / "ComfyUI"
    addon = comfyui / "custom_nodes" / "inference_warden"
    unit = pc / ".config/systemd/user/inference-warden.service"

    message = installer.setup(comfyui, settings(port=9000))

    assert "http://127.0.0.1:9000/v1" in message
    assert "slot_save_path" in message
    assert (addon / "address.txt").read_text() == "http://127.0.0.1:9000\n"
    assert f'ExecStart="{sys.executable}" -m inference_warden serve' in unit.read_text()

    installer.setup(comfyui, settings())  # updating is the same command
    installer.uninstall(comfyui)

    assert not addon.exists()
    assert not unit.exists()
    assert "disable --now inference-warden.service" in (pc / "systemctl.log").read_text()


def test_replaces_a_link_without_touching_its_target(pc):
    target = pc / "source"
    target.mkdir()
    (target / "gate.py").write_text("mine")
    addon = pc / "ComfyUI" / "custom_nodes" / "inference_warden"
    addon.symlink_to(target)
    installer.setup(pc / "ComfyUI", settings())
    assert not addon.is_symlink()
    assert (target / "gate.py").read_text() == "mine"


def test_leaves_unknown_folders_alone(pc):
    addon = pc / "ComfyUI" / "custom_nodes" / "inference_warden"
    addon.mkdir()
    (addon / "other.txt").write_text("someone else's")
    with pytest.raises(installer.SetupError, match="left alone"):
        installer.setup(pc / "ComfyUI", settings())
    assert (addon / "other.txt").exists()


def test_wrong_folder_is_explained(pc):
    with pytest.raises(installer.SetupError, match="not a ComfyUI folder"):
        installer.setup(pc, settings())


def test_unsupported_pc_is_explained(pc, monkeypatch):
    def no_card(self):
        raise FileNotFoundError("no AMD graphics card")

    monkeypatch.setattr(installer.Machine, "read", no_card)
    with pytest.raises(installer.SetupError, match="no AMD graphics card"):
        installer.setup(pc / "ComfyUI", settings())


def test_failing_systemctl_is_explained(pc):
    (pc / "bin" / "systemctl").write_text("#!/bin/sh\necho no session >&2\nexit 1\n")
    with pytest.raises(installer.SetupError, match="no session"):
        installer.setup(pc / "ComfyUI", settings())


def test_command_line_shows_errors_plainly(monkeypatch):
    monkeypatch.setenv("WARDEN_PORT", "9")
    monkeypatch.setattr(sys, "argv", ["inference-warden", "status"])
    with pytest.raises(SystemExit, match="not answering at http://127.0.0.1:9"):
        cli.main()

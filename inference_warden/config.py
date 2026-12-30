"""Settings, each overridable in the settings file or with a WARDEN_ environment variable."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

SETTINGS_FILE = Path.home() / ".config/inference-warden/settings.env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WARDEN_", env_file=SETTINGS_FILE, extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8090
    engine_url: str = "http://127.0.0.1:8080"
    comfy_url: str = "http://127.0.0.1:8188"

    # Must match "slot_save_path" in Strata's run config. /dev/shm lives in memory, not on disk.
    session_dir: Path = Path("/dev/shm/strata-sessions")  # nosec B108
    # Below this, re-reading the chat costs only a few seconds, so nothing is saved.
    min_tokens_to_save: int = 20_000
    # Memory that must stay free after a save, so the save does not push other programs into swap.
    ram_margin_gb: float = 3.0

    # Once another engine has waited this long, the card moves on after the current work.
    patience_s: float = 300.0
    # How long work may wait in line. Streamed replies can wait longer, thanks to the nudges.
    streamed_wait_s: float = 3600.0
    wait_s: float = 840.0
    nudge_every_s: float = 15.0

    # The card counts as free once less than this is in use.
    idle_vram_gb: float = 3.0
    vram_release_timeout_s: float = 30.0
    poll_s: float = 1.0

    @property
    def address(self) -> str:
        return f"http://{self.host}:{self.port}"

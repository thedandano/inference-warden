"""Reads memory, graphics-card and disk counters from Linux."""

from dataclasses import dataclass
from pathlib import Path

GB = 1e9
KIB = 1024
PAGE_BYTES = 4096
SECTOR_BYTES = 512
SECTORS_WRITTEN_COLUMN = 6


@dataclass(frozen=True)
class Reading:
    vram_used_gb: float
    ram_available_gb: float
    disk_written_gb: float
    swapped_out_gb: float


class Machine:
    def __init__(self, root: Path = Path("/")) -> None:
        self._root = root

    def read(self) -> Reading:
        return Reading(
            vram_used_gb=self._vram_used(),
            ram_available_gb=self._field("proc/meminfo", "MemAvailable:") * KIB / GB,
            disk_written_gb=self._disk_written(),
            swapped_out_gb=self._field("proc/vmstat", "pswpout") * PAGE_BYTES / GB,
        )

    def _vram_used(self) -> float:
        # A PC can have built-in graphics too; the card doing AI work is the one with most memory.
        cards = self._root.glob("sys/class/drm/card*/device/mem_info_vram_total")
        biggest = max(cards, key=lambda f: int(f.read_text()), default=None)
        if biggest is None:
            raise FileNotFoundError("no AMD graphics card memory counters under /sys/class/drm")
        return int(biggest.with_name("mem_info_vram_used").read_text()) / GB

    def _disk_written(self) -> float:
        # Only real drives have a "device" entry; loop devices and memory disks do not.
        drives = [link.parent for link in self._root.glob("sys/block/*/device")]
        sectors = sum(
            int((drive / "stat").read_text().split()[SECTORS_WRITTEN_COLUMN]) for drive in drives
        )
        return sectors * SECTOR_BYTES / GB

    def _field(self, path: str, name: str) -> int:
        for line in (self._root / path).read_text().splitlines():
            key, value, *_ = line.split()
            if key == name:
                return int(value)
        raise ValueError(f"{name} is missing from /{path}")

import pytest

from inference_warden.engines.machine import Machine


def fake_linux(root):
    files = {
        "sys/class/drm/card0/device/mem_info_vram_total": "500000000",
        "sys/class/drm/card0/device/mem_info_vram_used": "400000000",
        "sys/class/drm/card1/device/mem_info_vram_total": "17000000000",
        "sys/class/drm/card1/device/mem_info_vram_used": "16000000000",
        "sys/block/disk0/stat": "1 2 3 4 5 6 1500000 8",
        "sys/block/disk0/device/model": "SSD",
        "sys/block/disk1/stat": "1 2 3 4 5 6 500000 8",
        "sys/block/disk1/device/model": "SSD",
        "sys/block/loop0/stat": "1 2 3 4 5 6 900 8",
        "proc/meminfo": "MemTotal: 100 kB\nMemAvailable: 5000000 kB\n",
        "proc/vmstat": "pswpin 1\npswpout 1000000\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return Machine(root)


def test_reads_the_big_card_and_counters(tmp_path):
    reading = fake_linux(tmp_path).read()
    assert reading.vram_used_gb == 16
    assert reading.ram_available_gb == 5.12
    assert reading.disk_written_gb == 1.024
    assert reading.swapped_out_gb == 4.096


def test_missing_counters_are_named(tmp_path):
    machine = fake_linux(tmp_path)
    (tmp_path / "proc/vmstat").write_text("other 1\n")
    with pytest.raises(ValueError, match="pswpout"):
        machine.read()


def test_no_card(tmp_path):
    with pytest.raises(FileNotFoundError, match="AMD"):
        Machine(tmp_path).read()

"""macOS desktop: host readings stay fresh even with the process table blocked."""

import threading
from types import SimpleNamespace

import pytest

from warding import platform_compat as compat
from warding.dashboard import handlers_system as metrics


def test_native_cpu_interval_and_wrap(monkeypatch):
    readings = iter([(4294967286, 10, 5, 0), (5, 15, 85, 0), (5, 15, 85, 0), None])
    monkeypatch.setattr(compat, "macos_cpu_ticks", lambda: next(readings))
    monkeypatch.setattr(metrics, "_mac_cpu_sample", None)
    monkeypatch.setattr(
        metrics,
        "time",
        SimpleNamespace(monotonic=iter([1, 1.35, 4, 7]).__next__, sleep=lambda _: None),
    )
    assert metrics._mac_cpu_pct() == 20
    assert metrics._mac_cpu_pct() is None
    assert metrics._mac_cpu_pct() is None


def test_native_memory_excludes_cache_and_counts_only_physical_compression(monkeypatch):
    stats = SimpleNamespace(
        internal_page_count=600,
        purgeable_count=25,
        wire_count=125,
        compressor_page_count=100,
        total_uncompressed_pages_in_compressor=500,
        external_page_count=140,
    )
    monkeypatch.setattr(compat, "macos_vm_statistics", lambda: (stats, 38))
    monkeypatch.setattr(
        compat, "os", SimpleNamespace(sysconf=lambda key: 16384 if key == "SC_PAGE_SIZE" else 1024)
    )
    assert compat.macos_memory_usage() == (1024 * 16384, 800 * 16384)
    monkeypatch.setattr(compat, "macos_vm_statistics", lambda: (stats, 15))
    assert compat.macos_memory_usage() is None
    with pytest.raises(ValueError):
        metrics._macos_memory_gb(1024**3, "not a memory snapshot")


def test_macos_network_does_not_count_ip_aliases_or_loopback():
    output = """Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll
lo0 16384 <Link#1> 10 0 100000 10 0 100000 0
en0 1500 <Link#5> aa:bb 11 0 512 9 0 768 0
en0 1500 192.0.2 192.0.2.1 11 - 512 9 - 768 -
en0 1500 <Link#5> aa:bb 11 0 512 9 0 768 0
utun1 1280 <Link#9> 8 0 17 4 0 13 0
"""
    assert metrics._mac_network_totals(output) == (529, 781)


def test_process_scan_cannot_stall_host_or_spawn_replacements(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    done = threading.Event()
    calls = []

    def slow_scan(out):
        calls.append(True)
        started.set()
        release.wait(4)
        done.set()

    monkeypatch.setattr(metrics, "_apply_mcp_process_counts", slow_scan)
    monkeypatch.setattr(metrics, "_mac_scan_lock", threading.Lock())
    monkeypatch.setattr(metrics, "_proc_scan_cache", {})
    try:
        metrics._mac_process_snapshot({})
        assert started.wait(1) and not done.is_set()
        metrics._mac_process_snapshot({})
        assert len(calls) == 1
    finally:
        release.set()
        assert done.wait(2)
        assert metrics._mac_scan_lock.acquire(timeout=1)
        metrics._mac_scan_lock.release()

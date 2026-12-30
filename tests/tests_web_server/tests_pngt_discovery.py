# MIT License
#
# Copyright (c) [2026] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
# pylint: skip-file

"""apps.web.pngt_discovery: .pngt directory scan, mtime cache, and slug stability.

The slug-stability tests are the load-bearing ones here -- the API spec's "Session
Name vs Session ID" contract requires a session's slug to survive a rename, even
though a rename changes both session_name and the file's mtime (the cache's own
invalidation signal).
"""

import asyncio
import gzip
import json
import logging
import os
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import allure
import msgspec
import pytest

import apps.web.lap_analyzer_routes as routes
from apps.web.pngt_discovery import (CACHE_FILE, _dict_to_lap, _lap_to_dict, build_pngt_session_list,
                                     find_pngt_files, slugify)
from lib.event_counter import EventCounter
from lib.file_discovery import PARSE_TIME_STATS
from lib.logger import PngLogger
from lib.pngt import (DEFAULT_ENCODING, CompletedLap, DriverExportData, DriverRecord,
                      LapMetadata, LapRow, Sensor, SensorType, SessionDataEntry,
                      SessionMetadata, Track, write_session,
                      write_session_data_only)
from lib.pngt.archive import validate_pngt_zip

pytestmark = [allure.epic("Web app"), allure.feature("pngt discovery")]

logging.setLoggerClass(PngLogger)


def _logger() -> PngLogger:
    return logging.getLogger("test_pngt_discovery")


def _session(name="Test Session", timestamp="2024-06-01T14:32:00Z"):
    return SessionMetadata(
        session_uid=1,
        session_name=name,
        session_type="race",
        app_version="0.0.1-test",
        game_year=2026,
        formula="F1",
        game_version="1.00",
        timestamp=timestamp,
        track=Track(id=999, name="Fake Circuit"),
    )


def _sensors():
    return [Sensor(key="speed", label="Speed", unit="km/h", type=SensorType.CONTINUOUS,
                         encoding=DEFAULT_ENCODING)]


def _drivers():
    return [DriverRecord(driver_index=1, name="Driver A", team="Team A",
                         car_number=1, nationality="GB", platform="Steam")]


def _driver_data():
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=90000, valid=True, tyre_compound="Soft",
                             tyre_laps=1, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry={"lap_distance": [0.0, 100.0], "lap_time_ms": [0.0, 17.0], "frame_id": [0, 1],
                   "speed": [100.0, 110.0]},
    )
    return {1: DriverExportData(driver_index=1, completed_laps=[lap])}


def _write_pngt(path: Path, name="Test Session", timestamp="2024-06-01T14:32:00Z") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_session(path, _session(name, timestamp), _sensors(), _drivers(), _driver_data())


def _spy_on_opens(monkeypatch) -> list[Path]:
    """Record the path of every .pngt file opened for reading from here on, whichever lib.pngt function opens it."""
    opened = []

    def _validate(path):
        opened.append(path)
        return validate_pngt_zip(path)

    monkeypatch.setattr("lib.pngt.reader.validate_pngt_zip", _validate)
    return opened


async def _build_final(session_dir: Path):
    """Drain the async generator; return its last (entries, slug_map) yield, or
    ([], {}) if the directory had nothing to yield."""
    entries, slug_map = [], {}
    async for entries, slug_map in build_pngt_session_list(session_dir, _logger(), "0.0.1-test", EventCounter()):
        pass
    return entries, slug_map


# ----------------------------------------------------------------------------------------------------------------------
# find_pngt_files / slugify
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("File scan and slugs")
def test_find_pngt_files_recursive(tmp_path):
    _write_pngt(tmp_path / "a.pngt")
    _write_pngt(tmp_path / "nested" / "b.pngt")
    (tmp_path / "notes.txt").write_text("not a pngt file")

    found = {str(p) for p in find_pngt_files(tmp_path)}
    assert found == {"a.pngt", str(Path("nested") / "b.pngt")}


@pytest.mark.parametrize("name,expected", [
    ("Spa-Francorchamps Race 2024-06-01", "spa-francorchamps-race-2024-06-01"),
    ("League Race Night — Soft tyre test", "league-race-night-soft-tyre-test"),
    ("!!!", "session"),
    ("", "session"),
])
@allure.story("File scan and slugs")
def test_slugify(name, expected):
    assert slugify(name) == expected


# ----------------------------------------------------------------------------------------------------------------------
# build_pngt_session_list
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Session list")
async def test_missing_session_dir_yields_nothing(tmp_path):
    entries, slug_map = await _build_final(tmp_path / "does-not-exist")
    assert entries == []
    assert slug_map == {}


@allure.story("Session list")
async def test_basic_discovery(tmp_path):
    _write_pngt(tmp_path / "session.pngt")

    entries, slug_map = await _build_final(tmp_path)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.slug == "test-session"
    assert entry.rel_path == "session.pngt"
    assert entry.session.session_name == "Test Session"
    assert [d.name for d in entry.drivers] == ["Driver A"]
    assert [s.key for s in entry.sensors] == ["speed"]
    assert entry.laps_by_driver[1][0].lap_time_ms == 90000
    assert slug_map == {"test-session": "session.pngt"}


@allure.story("Session list")
async def test_sorted_newest_first_by_session_timestamp(tmp_path):
    _write_pngt(tmp_path / "older.pngt", name="Older", timestamp="2024-01-01T00:00:00Z")
    _write_pngt(tmp_path / "newer.pngt", name="Newer", timestamp="2024-06-01T00:00:00Z")

    entries, _ = await _build_final(tmp_path)

    assert [e.session.session_name for e in entries] == ["Newer", "Older"]


@allure.story("Session list")
async def test_slug_collision_gets_suffixed(tmp_path):
    _write_pngt(tmp_path / "a.pngt", name="Duplicate Name")
    _write_pngt(tmp_path / "b.pngt", name="Duplicate Name")

    entries, slug_map = await _build_final(tmp_path)

    slugs = sorted(e.slug for e in entries)
    assert slugs == ["duplicate-name", "duplicate-name-2"]
    assert set(slug_map) == set(slugs)


@allure.story("Session list")
@allure.title("A .pngt file with {problem} is skipped, logged as an error: {logs_error}")
@pytest.mark.parametrize("problem,logs_error", [
    ("no ZIP archive", False),
    ("an unsupported version", False),
    ("a damaged lap recording", True),
])
async def test_corrupt_file_skipped_without_aborting_scan(tmp_path, caplog, problem, logs_error):
    """Scans a good file next to a bad one: not a ZIP, a version this build can't read, or a broken session.json.

    Expected: only the good file is listed. The first two log no error, as the save viewer's scan warns about them.
    The last does, as that scan reads only the session data and can't notice."""
    _write_pngt(tmp_path / "good.pngt")
    bad = tmp_path / "bad.pngt"
    if problem == "no ZIP archive":
        bad.write_bytes(b"not a zip file")
    else:
        entry, content = ("header.json", '{"format": "pngt", "version": 999}') \
            if problem == "an unsupported version" else ("session.json", "not json")
        with zipfile.ZipFile(tmp_path / "good.pngt") as src, zipfile.ZipFile(bad, "w") as dst:
            assert entry in src.namelist()
            for name in src.namelist():
                dst.writestr(name, content if name == entry else src.read(name))

    with caplog.at_level(logging.DEBUG):
        entries, _ = await _build_final(tmp_path)

    assert [e.rel_path for e in entries] == ["good.pngt"]
    assert any(r.levelno >= logging.ERROR for r in caplog.records) is logs_error


# ----------------------------------------------------------------------------------------------------------------------
# Caching behaviour
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Caching")
@allure.title("A cached lap reads back with overtake_active {overtake_active}")
@pytest.mark.parametrize("overtake_active", [True, False, None])
def test_cached_lap_keeps_overtake_active(overtake_active):
    """Puts a lap row through the discovery cache's dict form and back.

    Expected: the same row, overtake_active included."""
    lap = LapRow(lap_number=3, lap_time_ms=90000, valid=True, tyre_compound="Soft", tyre_laps=1, pit_in_lap=False,
                 pit_out_lap=False, ers_harvest_limit_j=None, num_points=10, is_good=True,
                 overtake_active=overtake_active)
    assert _dict_to_lap(json.loads(json.dumps(_lap_to_dict(lap)))) == lap


@allure.story("Caching")
@allure.title("An unchanged file is not opened again on the second scan")
async def test_second_run_uses_cache_not_reparse(tmp_path, monkeypatch):
    """Scans a directory twice without changing it.

    Expected: the second scan lists the session from the cache and opens no file."""
    _write_pngt(tmp_path / "session.pngt")
    await _build_final(tmp_path)  # first run: populates the on-disk cache

    opened = _spy_on_opens(monkeypatch)

    entries, _ = await _build_final(tmp_path)

    assert len(entries) == 1
    assert opened == []


@allure.story("Caching")
async def test_modified_file_is_reparsed(tmp_path):
    path = tmp_path / "session.pngt"
    _write_pngt(path, name="Original Name")
    await _build_final(tmp_path)

    # Simulate a mutation (e.g. rename_session) by rewriting the file and bumping
    # its mtime forward, exactly what a real archive rewrite would do.
    time.sleep(0.01)
    _write_pngt(path, name="New Name")
    os.utime(path, (time.time() + 1, time.time() + 1))

    entries, _ = await _build_final(tmp_path)

    assert len(entries) == 1
    assert entries[0].session.session_name == "New Name"


@allure.story("Caching")
async def test_rename_preserves_slug_across_mtime_change(tmp_path):
    path = tmp_path / "session.pngt"
    _write_pngt(path, name="Original Name")
    first_entries, _ = await _build_final(tmp_path)
    original_slug = first_entries[0].slug
    assert original_slug == "original-name"

    time.sleep(0.01)
    _write_pngt(path, name="Renamed Session")
    os.utime(path, (time.time() + 1, time.time() + 1))

    entries, slug_map = await _build_final(tmp_path)

    assert len(entries) == 1
    assert entries[0].session.session_name == "Renamed Session"
    # The whole point: slug must not follow the new name.
    assert entries[0].slug == original_slug
    assert slug_map == {original_slug: "session.pngt"}


@allure.story("Caching")
async def test_deleted_file_pruned_from_cache(tmp_path):
    _write_pngt(tmp_path / "a.pngt")
    _write_pngt(tmp_path / "b.pngt")
    await _build_final(tmp_path)

    (tmp_path / "b.pngt").unlink()
    entries, _ = await _build_final(tmp_path)

    assert [e.rel_path for e in entries] == ["a.pngt"]

    cache_path = tmp_path / CACHE_FILE
    with open(cache_path, 'rb') as f:
        cache = msgspec.json.decode(gzip.decompress(f.read()))
    assert "b.pngt" not in cache


@allure.story("Caching")
@allure.title("A new app version parses an unchanged file again, opening it once")
async def test_app_version_change_invalidates_whole_cache(tmp_path, monkeypatch):
    """Scans a directory, then scans it again as another app version.

    Expected: the second scan ignores the cache and opens the unchanged file exactly once."""
    _write_pngt(tmp_path / "session.pngt")
    async for _ in build_pngt_session_list(tmp_path, _logger(), "0.0.1-test", EventCounter()):
        pass

    opened = _spy_on_opens(monkeypatch)

    entries = []
    async for entries, _ in build_pngt_session_list(tmp_path, _logger(), "0.0.2-test", EventCounter()):
        pass

    assert len(entries) == 1
    assert opened == [tmp_path / "session.pngt"]


@allure.story("Session list")
async def test_session_data_only_container_is_skipped_without_logging_a_failure(tmp_path, caplog):
    _write_pngt(tmp_path / "recording.pngt")
    write_session_data_only(tmp_path / "session.pngt", SessionDataEntry("session.json", b"{}"))

    with caplog.at_level(logging.DEBUG):
        entries, _slug_map = await _build_final(tmp_path)

    assert [e.rel_path for e in entries] == ["recording.pngt"]
    assert "failed" not in caplog.text


@allure.story("Session list")
async def test_container_with_both_sections_is_listed(tmp_path):
    write_session(tmp_path / "both.pngt", _session(), _sensors(), _drivers(), _driver_data(),
                  session_data=SessionDataEntry("both.json", b"{}"))

    entries, _slug_map = await _build_final(tmp_path)

    assert [e.rel_path for e in entries] == ["both.pngt"]


@allure.story("Classification")
@allure.title("Driver positions come from the session data, and survive the cache")
async def test_positions_from_classification(tmp_path):
    """List a file holding one finished driver and one saved mid-session, then list it again from cache.

    Expected: the final position where there is one, else the running position, both times."""
    session_data = {"classification-data": [
        {"index": 0, "track-position": 5, "final-classification": {"position": 2}},
        {"index": 1, "track-position": 7, "final-classification": None},
    ]}
    write_session(tmp_path / "race.pngt", _session(), _sensors(), _drivers(), _driver_data(),
                  session_data=SessionDataEntry("race.json", json.dumps(session_data).encode()))

    for _ in range(2):
        entries, _slug_map = await _build_final(tmp_path)
        assert entries[0].positions == {0: 2, 1: 7}


@allure.story("Parse times")
@allure.title("The lap analyzer scan records its parse times in the web server's stats, and logs them once at startup")
async def test_rebuild_records_parse_times_in_server_stats(tmp_path, monkeypatch, caplog):
    """Runs rebuild_lap_analyzer_cache() with a stand-in web server: as at startup, on a directory with one file, then as after a
    second file is saved.

    Expected: both sessions get listed, and m_stats, which the get-stats response reports, holds a parse time for
    each. Only the startup scan logs them, in one line. The function only logs exceptions, so a wrong argument would
    otherwise show up as an empty list."""
    _write_pngt(tmp_path / "session.pngt")
    monkeypatch.setattr(routes, "_sessions_cache", [])
    monkeypatch.setattr(routes, "_by_slug", {})
    monkeypatch.setattr(routes, "_cache_ready", asyncio.Event())
    server = SimpleNamespace(m_session_dir=tmp_path, m_logger=_logger(), m_ver_str="0.0.1-test", m_stats=EventCounter())

    def _lines():
        return [r.getMessage() for r in caplog.records if "parsed " in r.getMessage()]

    with caplog.at_level(logging.INFO):
        await routes.rebuild_lap_analyzer_cache(server, is_startup=True)
        startup = _lines()
        caplog.clear()
        _write_pngt(tmp_path / "second.pngt")
        await routes.rebuild_lap_analyzer_cache(server)

    assert len(startup) == 1
    assert startup[0].startswith("Lap-analyzer cache: parsed 1 files, process avg ")
    assert _lines() == []
    assert len(routes._sessions_cache) == 2
    assert server.m_stats.get_stats()[PARSE_TIME_STATS][CACHE_FILE]["count"] == 2

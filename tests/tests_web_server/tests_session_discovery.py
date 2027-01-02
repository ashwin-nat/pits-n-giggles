# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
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

"""Session discovery: filename parsing and session-list building.

Regression cover for the crash where a single `.json` whose name didn't match
`[Type]_[Track]_[YYYY]_[MM]_[DD]_[HH]_[mm]_[ss].json` raised IndexError out of
`parse_filename`, aborting the whole cache build (and skipping the cache write,
so every startup re-parsed the entire directory and failed again).
"""

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import allure
import pytest
from watchfiles import Change

import apps.web.save_viewer_routes as routes
from apps.web import session_discovery
from apps.web.session_discovery import (CACHE_FILE, _normalize_saved_at,
                                        build_session_list, load_session_json,
                                        parse_filename, to_slug)
from lib.event_counter import EventCounter
from lib.file_discovery import PARSE_TIME_STATS
from lib.logger import PngLogger
from lib.pngt import (DEFAULT_ENCODING, CompletedLap, DriverExportData, DriverRecord,
                      LapMetadata, Sensor, SensorType, SessionDataEntry,
                      SessionMetadata, Track, write_session,
                      write_session_data_only)

pytestmark = [allure.epic("Web app"), allure.feature("Session discovery")]

# ----------------------------------------------------------------------------------------------------------------------

logging.setLoggerClass(PngLogger)

_SAVED_AT = '2026-08-31 01:58:46 IST'
_EXPECTED_DATE = '2026-08-31T01:58:46'
_GOOD_NAME = 'Race_Sakhir_2026_08_31_01_58_46.json'


def _logger() -> PngLogger:
    return logging.getLogger("test_session_discovery")


def _save(saved_at: str = _SAVED_AT) -> dict:
    """A minimal but realistic P&G save payload."""
    return {
        'session-info': {
            'track-id': 'Sakhir',
            'session-type': 'Race',
            'formula': 'F1 Modern',
        },
        'classification-data': [{
            'is-player': True,
            'session-history': {
                'lap-history-data': [{'lap-time-in-ms': 95000, 'lap-valid-bit-flags': 15}],
            },
        }],
        'debug': {'timestamp': saved_at},
    }


def _lap_session():
    return SessionMetadata(
        session_uid=1, session_name="Test", session_type="race", app_version="0.0.1-test", game_year=2026,
        formula="F1", game_version="1.00", timestamp="2024-06-01T14:32:00Z", track=Track(id=999, name="Fake"))


def _lap_sensors():
    return [Sensor(key="speed", label="Speed", unit="km/h", type=SensorType.CONTINUOUS,
                         encoding=DEFAULT_ENCODING)]


def _lap_drivers():
    return [DriverRecord(driver_index=1, name="Driver A", team="Team A", car_number=1,
                         nationality="GB", platform="Steam")]


def _lap_driver_data():
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=90000, valid=True, tyre_compound="Soft",
                             tyre_laps=1, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry={"lap_distance": [0.0, 100.0], "lap_time_ms": [0.0, 17.0], "frame_id": [0, 1],
                   "speed": [100.0, 110.0]})
    return {1: DriverExportData(driver_index=1, completed_laps=[lap])}


def _write(directory: Path, name: str, payload) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding='utf-8')
    return path


async def _build(session_dir: Path, stats: EventCounter | None = None) -> list:
    sessions = []
    async for batch, _slug_map in build_session_list(session_dir, _logger(), '0.0.0-test', stats or EventCounter()):
        sessions = batch
    return sessions


# -------------------------------------- parse_filename ----------------------------------------------------------------

@allure.story("Filename parsing")
def test_parse_filename_reads_a_well_formed_name():
    meta = parse_filename(Path(_GOOD_NAME))
    assert meta == {'sessionType': 'Race', 'track': 'Sakhir', 'date': _EXPECTED_DATE}


@allure.story("Filename parsing")
def test_parse_filename_handles_multi_word_session_types():
    meta = parse_filename(Path('Short_Qualifying_Zandvoort_2026_02_07_11_33_48.json'))
    assert meta['sessionType'] == 'Short Qualifying'
    assert meta['track'] == 'Zandvoort'


@pytest.mark.parametrize('name', [
    'awesome_race.json',          # user-renamed save - the reported crash
    'notes.json',                 # foreign single-word file
    'sessions.json',              # the save-viewer's own demo index
    'a_b_c_d_e.json',             # five segments: one short of the slice
    'Race_Spa_2026_08_31_01_58.json',      # truncated date
    'one_two_three_four_five_six.json',    # six segments, but not digits
])
@allure.story("Filename parsing")
def test_parse_filename_never_raises_on_a_non_conforming_name(name):
    """Filenames are user-editable, so this must degrade rather than raise."""
    meta = parse_filename(Path(name))
    assert meta['date'] == ''
    assert meta['track'] == Path(name).stem
    assert meta['sessionType'] == ''


# -------------------------------------- _normalize_saved_at -----------------------------------------------------------

@pytest.mark.parametrize('saved_at,expected', [
    ('2026-08-31 01:58:46 IST', '2026-08-31T01:58:46'),
    # Windows hands back multi-word zone names from %Z - only the first two fields count
    ('2026-01-26 22:14:52 GMT Standard Time', '2026-01-26T22:14:52'),
    ('2026-01-26 22:14:52 ', '2026-01-26T22:14:52'),
    ('2026-01-26 22:14:52', '2026-01-26T22:14:52'),
    ('garbage', ''),
    ('', ''),
    (None, ''),
])
@allure.story("Filename parsing")
def test_normalize_saved_at(saved_at, expected):
    assert _normalize_saved_at(saved_at) == expected


# -------------------------------------- build_session_list ------------------------------------------------------------

@allure.story("Session list")
async def test_renaming_a_save_preserves_all_of_its_metadata(tmp_path):
    """The filename is cosmetic: metadata comes from inside the file."""
    _write(tmp_path, _GOOD_NAME, _save())
    _write(tmp_path, 'awesome_race.json', _save())

    by_slug = {s['slug']: s for s in await _build(tmp_path)}
    original = by_slug[to_slug(Path(_GOOD_NAME))]
    renamed = by_slug['awesome-race']

    for field in ('sessionType', 'track', 'date', 'formula', 'validLapCount'):
        assert renamed[field] == original[field], f'{field} did not survive the rename'
    assert renamed['date'] == _EXPECTED_DATE


@allure.story("Session list")
async def test_one_unparseable_file_does_not_take_down_the_others(tmp_path):
    """The reported bug: a single bad name aborted the entire build."""
    _write(tmp_path, _GOOD_NAME, _save())
    _write(tmp_path, 'notes.json', {'hello': 'world'})
    _write(tmp_path, 'sessions.json', [1, 2, 3])   # top-level array: not a dict

    sessions = await _build(tmp_path)

    assert len(sessions) == 3
    good = next(s for s in sessions if s['slug'] == to_slug(Path(_GOOD_NAME)))
    assert good['date'] == _EXPECTED_DATE
    assert good['track'] == 'Sakhir'


@allure.story("Session list")
async def test_cache_is_written_even_when_a_file_is_unparseable(tmp_path):
    """Aborting before the cache write made every startup re-parse the whole directory."""
    _write(tmp_path, _GOOD_NAME, _save())
    _write(tmp_path, 'notes.json', {'hello': 'world'})

    await _build(tmp_path)

    assert (tmp_path / CACHE_FILE).exists()


@allure.story("Session list")
async def test_entries_always_carry_a_sortable_date(tmp_path):
    """A blank date would silently sink the session to the bottom of the list."""
    _write(tmp_path, 'notes.json', {'hello': 'world'})

    entry = (await _build(tmp_path))[0]

    assert entry['date']            # falls back to the file mtime
    assert entry['date'] != ''


@allure.story("Session list")
async def test_in_file_timestamp_wins_over_a_contradictory_filename(tmp_path):
    """`debug.timestamp` is authoritative; the filename's date is only a fallback."""
    _write(tmp_path, 'Race_Sakhir_1999_01_01_00_00_00.json', _save())

    entry = (await _build(tmp_path))[0]

    assert entry['date'] == _EXPECTED_DATE


@allure.story("Session list")
async def test_filename_date_is_used_when_the_save_has_no_timestamp(tmp_path):
    """Older saves predate the debug block - they must still order correctly."""
    payload = _save()
    del payload['debug']
    _write(tmp_path, _GOOD_NAME, payload)

    entry = (await _build(tmp_path))[0]

    assert entry['date'] == _EXPECTED_DATE


@allure.story("Session list")
@allure.title("Session list entry carries the save's game year ({game_year})")
@pytest.mark.parametrize('game_year', [25, None])
async def test_entry_carries_game_year(tmp_path, game_year):
    """The save viewer scopes session URLs by game year. Expected: `gameYear` matches the save's
    `game-year`, and is left out when the save has none."""
    payload = _save()
    if game_year is not None:
        payload['game-year'] = game_year
    _write(tmp_path, _GOOD_NAME, payload)

    entry = (await _build(tmp_path))[0]

    assert entry.get('gameYear') == game_year


# -------------------------------------- .pngt containers --------------------------------------------------------------

def _container(directory: Path, name: str, payload=None, *, lap_telemetry: bool = False) -> Path:
    """A .pngt holding `payload` as its session_data section, plus a lap recording if asked."""
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = None if payload is None else SessionDataEntry(
        Path(name).with_suffix('.json').name, json.dumps(payload).encode('utf-8'))
    if lap_telemetry:
        write_session(path, _lap_session(), _lap_sensors(), _lap_drivers(), _lap_driver_data(), session_data=entry)
    else:
        write_session_data_only(path, entry)
    return path


@allure.story("Containers")
async def test_session_data_only_container_is_listed(tmp_path):
    _container(tmp_path, _GOOD_NAME.replace('.json', '.pngt'), _save())

    sessions = await _build(tmp_path)

    assert [s['track'] for s in sessions] == ['Sakhir']
    assert sessions[0]['date'] == _EXPECTED_DATE
    assert sessions[0]['validLapCount'] == 1


@allure.story("Containers")
async def test_container_with_lap_telemetry_is_listed_by_its_session_data(tmp_path):
    _container(tmp_path, _GOOD_NAME.replace('.json', '.pngt'), _save(), lap_telemetry=True)

    sessions = await _build(tmp_path)

    assert [s['track'] for s in sessions] == ['Sakhir']


@allure.story("Containers")
async def test_container_without_session_data_is_not_listed(tmp_path):
    """A lap recording on its own is the lap analyzer's file, not a save-viewer session."""
    _container(tmp_path, 'Race_Spa_2026_08_31_01_58_46.pngt', lap_telemetry=True)
    _write(tmp_path, _GOOD_NAME, _save())

    sessions = await _build(tmp_path)

    assert [s['track'] for s in sessions] == ['Sakhir']


@allure.story("Containers")
async def test_loose_json_and_container_are_listed_together(tmp_path):
    _write(tmp_path, _GOOD_NAME, _save())
    _container(tmp_path, 'Race_Spa_2026_09_01_01_58_46.pngt', _save(), lap_telemetry=True)

    assert len(await _build(tmp_path)) == 2


@allure.story("Containers")
async def test_container_session_data_loads_by_slug(tmp_path, monkeypatch):
    # The minimal payload is not a full save, so skip the derived-field recompute
    monkeypatch.setattr('apps.web.session_discovery.check_recompute_json', lambda _data: False)
    _container(tmp_path, _GOOD_NAME.replace('.json', '.pngt'), _save())
    slug_map = {}
    async for _sessions, slug_map in build_session_list(tmp_path, _logger(), '0.0.0-test', EventCounter()):
        pass

    data = await load_session_json(tmp_path, slug_map, to_slug(Path(_GOOD_NAME)))

    assert data['session-info']['track-id'] == 'Sakhir'


@allure.story("Load")
@allure.title("A replaced session is read again, and the other loaded ones stay cached")
async def test_replaced_session_is_read_again(tmp_path, monkeypatch):
    """Loads two sessions, then replaces both files. The folder watcher reports only the first, as a different
    spelling of its path.

    Expected: the first now loads its new data. The second still loads what it had, which shows that only the
    reported file was dropped."""
    async def _one_change(*_args, **_kwargs):
        yield {(Change.modified, str(tmp_path / "import" / ".." / "first.json"))}

    async def _no_rebuild(_server):
        pass
    monkeypatch.setattr(routes, "awatch", _one_change)
    monkeypatch.setattr(routes, "rebuild_session_cache", _no_rebuild)
    monkeypatch.setattr(session_discovery, "check_recompute_json", lambda _data: False)
    slug_map = {"first": "first.json", "second": "second.json"}

    async def _load_both():
        return [(await load_session_json(tmp_path, slug_map, slug))["version"] for slug in slug_map]

    def _write_both(version):
        for name in slug_map.values():
            (tmp_path / name).write_text(json.dumps({"version": version}), encoding="utf-8")

    _write_both(1)
    assert await _load_both() == [1, 1]
    _write_both(2)
    await routes.sessions_watch_loop(SimpleNamespace(m_session_dir=tmp_path, m_logger=_logger()))

    assert await _load_both() == [2, 1]


@allure.story("Containers")
async def test_load_session_json_none_for_container_without_session_data(tmp_path):
    path = _container(tmp_path, 'Race_Spa_2026_08_31_01_58_46.pngt', lap_telemetry=True)

    assert await load_session_json(tmp_path, {'x': path.name}, 'x') is None


@allure.story("Containers")
async def test_corrupt_container_does_not_take_down_the_others(tmp_path):
    (tmp_path / 'Race_Spa_2026_09_01_01_58_46.pngt').write_bytes(b'not a zip')
    _write(tmp_path, _GOOD_NAME, _save())

    sessions = await _build(tmp_path)

    assert 'Sakhir' in [s['track'] for s in sessions]


_FUTURE_VERSION = Path(__file__).parent.parent / "pngt_sample_data" / "reject_future_version.pngt"


@allure.story("Unreadable container")
async def test_build_session_list_skips_unreadable_container(tmp_path):
    """A .pngt of a version this build can't read is scanned.
    Expected: the file is left out of the list and the scan does not raise."""
    (tmp_path / "Race_Sakhir_2026_08_31_01_58_46.pngt").write_bytes(_FUTURE_VERSION.read_bytes())
    batches = [b async for b in build_session_list(tmp_path, _logger(), "1.0", EventCounter())]

    assert not batches


@allure.story("Unreadable container")
@allure.title("The session API answers 422 for an unreadable container")
async def test_api_session_unreadable_container_returns_422(tmp_path, monkeypatch):
    """GET /save-viewer/api/sessions/<slug> for a container of an unsupported version.
    Expected: HTTP 422 with the reason in `error`, not an unhandled exception."""
    import asyncio
    from http import HTTPStatus
    from types import SimpleNamespace

    import apps.web.save_viewer_routes as routes

    (tmp_path / "future.pngt").write_bytes(_FUTURE_VERSION.read_bytes())
    handlers = {}

    def http_route(path, **_):
        return lambda fn: handlers.setdefault(path, fn)

    server = SimpleNamespace(http_route=http_route, http_route_compressed=http_route, m_session_dir=tmp_path, m_logger=_logger())
    ready = asyncio.Event()
    ready.set()
    monkeypatch.setattr(routes, "_cache_ready", ready)
    monkeypatch.setattr(routes, "_slug_map", {"future": "future.pngt"})
    routes.define_save_viewer_routes(server)

    body, status = await handlers["/save-viewer/api/sessions/<slug>"]("future")

    assert status == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "Unsupported pngt version" in body["error"]


@allure.story("Parse times")
@allure.title("Session parse times go into the stats, and cached files add none")
async def test_parse_times_go_into_stats(tmp_path):
    """Scans two saves, then scans them again unchanged.

    Expected: a count of 2 under the session cache's filename, naming one save as the slowest. The second scan changes
    nothing."""
    _write(tmp_path, "one.json", _save())
    _write(tmp_path, "two.json", _save())
    stats = EventCounter()

    await _build(tmp_path, stats)
    first = stats.get_stats()
    await _build(tmp_path, stats)

    assert first[PARSE_TIME_STATS][CACHE_FILE]["count"] == 2
    assert first[PARSE_TIME_STATS][CACHE_FILE]["max_label"] in {"one.json", "two.json"}
    assert stats.get_stats() == first


@allure.story("Parse times")
@allure.title("The save viewer scan records its parse times and reports a summary of the sessions")
async def test_rebuild_records_parse_times_in_server_stats(tmp_path, monkeypatch, caplog):
    """Runs rebuild_session_cache() with a stand-in web server: as at startup, on a directory with one file, then as after a
    second file is saved.

    Expected: both sessions get listed, and m_stats, which the get-stats response reports, holds a parse time for
    each. Only the startup scan logs them, in one line. Each scan reports its session count once. The function only logs exceptions, so a wrong argument would
    otherwise show up as an empty list."""
    _write(tmp_path, "one.json", _save())
    monkeypatch.setattr(routes, "_sessions_cache", [])
    monkeypatch.setattr(routes, "_slug_map", {})
    monkeypatch.setattr(routes, "_cache_ready", asyncio.Event())
    summaries = []
    server = SimpleNamespace(m_session_dir=tmp_path, m_logger=_logger(), m_ver_str="0.0.1-test", m_stats=EventCounter(),
                             m_on_sessions_scanned=summaries.append)

    def _lines():
        return [r.getMessage() for r in caplog.records if "parsed " in r.getMessage()]

    with caplog.at_level(logging.INFO):
        await routes.rebuild_session_cache(server, is_startup=True)
        startup = _lines()
        caplog.clear()
        _write(tmp_path, "two.json", _save())
        await routes.rebuild_session_cache(server)

    assert len(startup) == 1
    assert startup[0].startswith("Session cache: parsed 1 files, process avg ")
    assert _lines() == []
    assert len(routes._sessions_cache) == 2
    assert [summary["count"] for summary in summaries] == [1, 2]
    assert server.m_stats.get_stats()[PARSE_TIME_STATS][CACHE_FILE]["count"] == 2


@allure.story("Summary for the launcher")
@allure.title("A missing sessions folder is reported as no sessions")
async def test_missing_folder_reports_no_sessions(tmp_path, monkeypatch):
    """Scans a sessions folder that does not exist, e.g. on an unplugged drive.

    Expected: an empty summary, or the launcher would say that it is looking for sessions forever."""
    monkeypatch.setattr(routes, "_cache_ready", asyncio.Event())
    summaries = []
    server = SimpleNamespace(m_session_dir=tmp_path / "missing", m_logger=_logger(),
                             m_on_sessions_scanned=summaries.append)

    await routes.rebuild_session_cache(server)

    assert summaries == [{"count": 0, "latest": None}]


@allure.story("Summary for the launcher")
@pytest.mark.parametrize("count", [0, 2])
@allure.title("The summary of {count} sessions names the newest")
def test_sessions_summary(count):
    """Summarises a session list, which is sorted newest first.

    Expected: the count, and the type, track and date of the first entry, or None without sessions."""
    sessions = [
        {"sessionType": "Race", "track": "Monza", "date": "2026-11-15T12:00:00", "slug": "b"},
        {"sessionType": "Short Quali", "track": "Spa", "date": "2026-11-14T12:00:00", "slug": "a"},
    ][:count]

    assert routes.build_sessions_summary(sessions) == {
        "count": count,
        "latest": {"session-type": "Race", "track": "Monza", "date": "2026-11-15T12:00:00"} if count else None,
    }

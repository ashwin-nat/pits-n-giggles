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

"""apps.web.lap_analyzer_routes: _update_cached_session_name, the recording links and the
telemetry route's lap decoding, the logic in this module worth unit testing directly
(everything else is route wiring, covered by the manual smoke script per this repo's
convention -- see apps/web/test_viewer_api.py).
"""

import asyncio
import dataclasses
import logging
import shutil
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace

import allure
import msgspec
import numpy as np
import pytest

import apps.web.lap_analyzer_routes as routes
from apps.web.pngt_discovery import PngtSessionEntry
from lib.pngt import (CompletedLap, DriverExportData, DriverRecord, EnvironmentTelemetryData,
                      LapMetadata, Session, Sensor,
                      SensorEncoding, SensorType, SessionLaps, SessionMetadata, Track,
                      read_lap_telemetry, write_session)

pytestmark = [allure.epic("Web app"), allure.feature("Lap analyzer routes")]


def _entry(slug: str, name: str) -> PngtSessionEntry:
    session = Session(
        session_uid=1, session_name=name, session_type="race", app_version="1.0",
        game_year=2026, formula="F1", game_version="1.0", timestamp="2024-01-01T00:00:00Z",
        track=Track(id=1, name="Test Track"), laps=SessionLaps(count=1, session_best=None),
    )
    return PngtSessionEntry(
        slug=slug, rel_path=f"{slug}.pngt", session=session, drivers=[], sensors=[], laps_by_driver={},
    )


@allure.story("Session rename")
def test_update_cached_session_name_updates_by_slug_entry(monkeypatch):
    entry = _entry("spa-race", "Original Name")
    monkeypatch.setattr(routes, "_sessions_cache", [entry])
    monkeypatch.setattr(routes, "_by_slug", {"spa-race": entry})

    routes._update_cached_session_name("spa-race", "New Name")

    assert routes._by_slug["spa-race"].session.session_name == "New Name"
    assert routes._sessions_cache[0].session.session_name == "New Name"


@allure.story("Session rename")
def test_update_cached_session_name_preserves_slug(monkeypatch):
    """The slug is the dict key and the entry's own .slug field -- neither should
    ever change on a rename, only session_name."""
    entry = _entry("spa-race", "Original Name")
    monkeypatch.setattr(routes, "_sessions_cache", [entry])
    monkeypatch.setattr(routes, "_by_slug", {"spa-race": entry})

    routes._update_cached_session_name("spa-race", "New Name")

    assert routes._by_slug["spa-race"].slug == "spa-race"
    assert set(routes._by_slug.keys()) == {"spa-race"}


@allure.story("Session rename")
def test_update_cached_session_name_leaves_other_entries_untouched(monkeypatch):
    renamed = _entry("spa-race", "Original Name")
    other = _entry("monza-race", "Monza Race")
    monkeypatch.setattr(routes, "_sessions_cache", [renamed, other])
    monkeypatch.setattr(routes, "_by_slug", {"spa-race": renamed, "monza-race": other})

    routes._update_cached_session_name("spa-race", "New Name")

    assert routes._by_slug["monza-race"].session.session_name == "Monza Race"
    names = {e.slug: e.session.session_name for e in routes._sessions_cache}
    assert names == {"spa-race": "New Name", "monza-race": "Monza Race"}


@allure.story("Session rename")
def test_update_cached_session_name_does_not_mutate_original_entry(monkeypatch):
    """PngtSessionEntry/SessionMetadata are frozen -- this must build new instances,
    not attempt (and fail) to mutate the old one in place."""
    entry = _entry("spa-race", "Original Name")
    monkeypatch.setattr(routes, "_sessions_cache", [entry])
    monkeypatch.setattr(routes, "_by_slug", {"spa-race": entry})

    routes._update_cached_session_name("spa-race", "New Name")

    assert entry.session.session_name == "Original Name"


# -------------------------------------- recording <-> session links ---------------------------------------------------

from apps.web.save_viewer_routes import link_recordings_to_sessions


@allure.story("Recording links")
def test_container_links_to_its_own_session():
    slug_map = {"race-spa": "2026_11_03/Race_Spa_2026_11_03_10_00_00.pngt"}
    assert link_recordings_to_sessions(["2026_11_03/Race_Spa_2026_11_03_10_00_00.pngt"], slug_map) == {
        "2026_11_03/Race_Spa_2026_11_03_10_00_00.pngt": "race-spa"}


@allure.story("Recording links")
def test_loose_recording_pairs_with_the_json_of_the_same_name():
    slug_map = {"race-spa": "race-info/Race_Spa_2026_11_03_10_00_00.json"}
    links = link_recordings_to_sessions(["telemetry/Race_Spa_2026_11_03_10_00_00.pngt"], slug_map)
    assert links == {"telemetry/Race_Spa_2026_11_03_10_00_00.pngt": "race-spa"}


@allure.story("Recording links")
def test_just_in_case_and_manual_markers_are_ignored_when_pairing():
    slug_map = {"jic": "race-info/Race_Spa_Just_in_case_2026_11_03_10_00_00.json",
                "man": "race-info/Quali_Spa_Manual_2026_11_03_11_00_00.json"}
    links = link_recordings_to_sessions(
        ["telemetry/Race_Spa_2026_11_03_10_00_00.pngt", "telemetry/Quali_Spa_2026_11_03_11_00_00.pngt"], slug_map)
    assert list(links.values()) == ["jic", "man"]


@allure.story("Recording links")
def test_save_stamped_a_few_seconds_later_still_pairs():
    slug_map = {"man": "race-info/Race_Suzuka_Manual_2026_10_17_10_34_14.json"}
    links = link_recordings_to_sessions(["telemetry/Race_Suzuka_2026_10_17_10_34_13.pngt"], slug_map)
    assert links == {"telemetry/Race_Suzuka_2026_10_17_10_34_13.pngt": "man"}


@allure.story("Recording links")
def test_a_nearby_session_is_not_taken_from_a_recording_that_matches_it_exactly():
    slug_map = {"s": "race-info/Race_Suzuka_2026_10_17_10_34_14.json"}
    links = link_recordings_to_sessions(
        ["telemetry/Race_Suzuka_2026_10_17_10_34_13.pngt", "telemetry/Race_Suzuka_2026_10_17_10_34_14.pngt"], slug_map)
    assert links == {"telemetry/Race_Suzuka_2026_10_17_10_34_14.pngt": "s"}


@allure.story("Recording links")
def test_unrelated_recording_and_a_far_stamp_do_not_pair():
    slug_map = {"s": "race-info/Race_Spa_2026_11_03_10_00_00.json"}
    assert link_recordings_to_sessions(
        ["telemetry/Race_Spa_2026_11_03_10_00_06.pngt", "telemetry/Race_Monza_2026_11_03_10_00_00.pngt"], slug_map) == {}

# -------------------------------------- telemetry route -----------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "pngt_sample_data"


def _write_recording(session_dir, environment_telemetry=None):
    """One public driver (index 1) with one lap."""
    session = SessionMetadata(
        session_uid=1, session_name="Spa Race", session_type="race", app_version="1.0", game_year=2026,
        formula="F1", game_version="1.0", timestamp="2024-01-01T00:00:00Z", track=Track(id=1, name="Spa"))
    sensors = [Sensor(key="speed", label="Speed", unit="km/h", type=SensorType.CONTINUOUS,
                            encoding=SensorEncoding(scale=1, order=1))]
    drivers = [DriverRecord(driver_index=1, name="A", team="T", car_number=1, nationality=None, platform=None)]
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=90000, valid=True, tyre_compound="Soft", tyre_laps=1,
                             pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry={"lap_distance": [0.0, 50.0, 100.0, 150.0], "lap_time_ms": [0.0, 10.0, 20.0, 30.0],
                   "frame_id": [1, 2, 3, 4], "speed": [100.0, float("nan"), 120.0, 130.0]})
    path = session_dir / "spa.pngt"
    write_session(path, session, sensors, drivers, {1: DriverExportData(driver_index=1, completed_laps=[lap])},
                  environment_telemetry)
    return path


def _server(session_dir):
    return SimpleNamespace(m_session_dir=session_dir, m_logger=logging.getLogger("test_lap_analyzer_routes"))


@pytest.mark.parametrize("case", ["nan_samples_v1", "nan_samples_v2", "v3_nan_samples"])
@allure.title("The telemetry route sends a lap decoded, as JSON arrays of float32 values ({case})")
@allure.story("Telemetry")
def test_lap_is_sent_decoded_as_float32(tmp_path, case):
    """Read a lap through the telemetry route's helper from a sample file of each format version.

    Expected: a JSON object holding every array read_lap_telemetry() decodes, each value reading back to the same
    float32, with null for the NaN samples. Only the version 3 file sends frame_id."""
    path = Path(shutil.copy(SAMPLE_DIR / f"{case}.pngt", tmp_path))
    entry = dataclasses.replace(_entry("spa-race", "Spa Race"), rel_path=path.name)

    sent = msgspec.json.decode(routes._read_lap_json(_server(tmp_path), entry, 0, 1))

    expected = read_lap_telemetry(path, 0, 1)
    assert sent.keys() == expected.keys()
    for key, values in expected.items():
        as_float32 = np.array([np.nan if v is None else v for v in sent[key]], dtype=np.float32)
        np.testing.assert_array_equal(as_float32, values, err_msg=key)
    assert [v is None for v in sent["speed"]] == [True, False, True, True, False, False, False, True]
    assert ("frame_id" in sent) is (case == "v3_nan_samples")


@allure.title("The telemetry route answers a lap that isn't recorded with LAP_NOT_FOUND")
@allure.story("Telemetry")
def test_unrecorded_lap_is_lap_not_found(tmp_path):
    """Read lap 99 of a recording that holds only lap 1 through the telemetry route's helper.

    Expected: a 404 LAP_NOT_FOUND request error."""
    path = _write_recording(tmp_path)
    entry = dataclasses.replace(_entry("spa-race", "Spa Race"), rel_path=path.name)

    with pytest.raises(routes._TelemetryRequestError) as exc:
        routes._read_lap_json(_server(tmp_path), entry, 1, 99)

    assert (exc.value.code, exc.value.status) == ("LAP_NOT_FOUND", HTTPStatus.NOT_FOUND)


# -------------------------------------- environment route ---------------------------------------------------------------

def _environment_entry():
    return dataclasses.replace(_entry("spa", "Spa Race"), rel_path="spa.pngt")


@allure.title("The environment route sends every sample of every environment sensor, as recorded")
@allure.story("Environment telemetry")
def test_environment_samples_are_sent_as_recorded(tmp_path):
    """Read a recording with a weather and a track temperature sensor, one temperature sample missing and the
    weather unchanged between two samples.

    Expected: exactly frame_id and the two sensors, one value per recorded sample with repeats kept, null for the
    missing one."""
    sensors = [Sensor(key="weather", label="Weather", unit="", type=SensorType.DISCRETE,
                      encoding=SensorEncoding(scale=1, order=0)),
               Sensor(key="track_temp", label="Track Temperature", unit="C", type=SensorType.CONTINUOUS,
                      encoding=SensorEncoding(scale=1, order=1))]
    _write_recording(tmp_path, EnvironmentTelemetryData(sensors=sensors, telemetry={
        "frame_id": [10, 40, 70], "weather": [0, 0, 3], "track_temp": [31, float("nan"), 30]}))

    body = routes._read_environment_json(_server(tmp_path), _environment_entry())

    assert msgspec.json.decode(body) == {"frame_id": [10.0, 40.0, 70.0], "weather": [0.0, 0.0, 3.0],
                                         "track_temp": [31.0, None, 30.0]}


@allure.title("The environment route sends an empty object for a recording without environment sensors")
@allure.story("Environment telemetry")
def test_recording_without_environment_sensors_sends_an_empty_object(tmp_path):
    """Read a recording written without environment telemetry.

    Expected: an empty JSON object, not an error."""
    _write_recording(tmp_path)

    assert msgspec.json.decode(routes._read_environment_json(_server(tmp_path), _environment_entry())) == {}


@allure.title("The environment route answers an unreadable recording with INTERNAL_ERROR")
@allure.story("Environment telemetry")
def test_unreadable_recording_is_internal_error(tmp_path):
    """Read a file that is not a .pngt.

    Expected: the route's INTERNAL_ERROR with status 500."""
    (tmp_path / "spa.pngt").write_bytes(b"not a zip")

    with pytest.raises(routes._TelemetryRequestError) as caught:
        routes._read_environment_json(_server(tmp_path), _environment_entry())

    assert (caught.value.code, caught.value.status) == ("INTERNAL_ERROR", HTTPStatus.INTERNAL_SERVER_ERROR)


def _environment_route(monkeypatch, session_dir):
    """The registered environment route handler and the registrar it was registered with, over one cached session."""
    registered = {}

    class _Server:
        m_session_dir = session_dir
        m_logger = logging.getLogger("test_lap_analyzer_routes")

        def __getattr__(self, name):
            if not name.startswith("http_route"):
                raise AttributeError(name)
            return lambda path, **_: lambda handler: registered.setdefault(path, (name, handler))

    ready = asyncio.Event()
    ready.set()
    monkeypatch.setattr(routes, "_cache_ready", ready)
    monkeypatch.setattr(routes, "_by_slug", {"spa": _environment_entry()})
    routes.define_lap_analyzer_routes(_Server())
    return registered["/lap-analyzer/api/v1/sessions/<session_id>/environment"]


@allure.title("The environment route is compressed and answers a known session with JSON")
@allure.story("Environment telemetry")
async def test_environment_route_answers_a_known_session(tmp_path, monkeypatch):
    """Call the registered handler for a recording without environment sensors.

    Expected: registered as a compressed route, answering 200 with an empty JSON object."""
    _write_recording(tmp_path)
    registrar, handler = _environment_route(monkeypatch, tmp_path)

    assert registrar == "http_route_compressed"
    assert await handler("spa") == (b"{}", HTTPStatus.OK, {"Content-Type": "application/json"})


@allure.title("The environment route answers an unknown session with SESSION_NOT_FOUND")
@allure.story("Environment telemetry")
async def test_environment_route_unknown_session(tmp_path, monkeypatch):
    """Call the registered handler with a session id that isn't cached.

    Expected: a 404 naming SESSION_NOT_FOUND."""
    _, handler = _environment_route(monkeypatch, tmp_path)

    body, status = await handler("monza")

    assert status == HTTPStatus.NOT_FOUND
    assert "SESSION_NOT_FOUND" in str(body)

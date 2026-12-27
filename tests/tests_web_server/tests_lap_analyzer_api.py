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

"""apps.web.lap_analyzer_api: pure lib/pngt DTO -> API JSON mapping.

title_case_session_type and the field mappings are pinned to match
apps/lap-analyzer/src/providers/LocalFileProvider.ts's own mapping exactly -- that
equivalence is what Phase 6's exit criterion ("no behavioural difference between
LocalFileProvider and RemoteApiProvider") actually depends on.
"""

import dataclasses

import allure
import pytest
from pydantic import ValidationError

from apps.web.lap_analyzer_api import (RenameSessionRequest, api_error,
                                       driver_to_api, laps_by_driver_to_api,
                                       lap_to_api, session_summary_to_api,
                                       session_to_api,
                                       title_case_session_type)
from apps.web.pngt_discovery import PngtSessionEntry
from lib.pngt import (DEFAULT_ENCODING, LapRow, Driver, Session,
                      Sensor, SensorType, SessionBest, SessionLaps, Track)

pytestmark = [allure.epic("Web app"), allure.feature("Lap analyzer API")]


@pytest.mark.parametrize("raw,expected", [
    ("race", "Race"),
    ("time_trial", "Time Trial"),
    ("qualifying", "Qualifying"),
    ("", ""),
    ("one_shot_qualifying_shootout", "One Shot Qualifying Shootout"),
])
@allure.story("Session mapping")
def test_title_case_session_type(raw, expected):
    assert title_case_session_type(raw) == expected


def _entry(session_best=SessionBest(driver_index=1, lap_number=2, lap_time_ms=90000)):
    session = Session(
        session_uid=1, session_name="Test Session", session_type="time_trial",
        app_version="1.4.2", game_year=2026, formula="F1", game_version="1.05",
        timestamp="2024-06-01T14:32:00Z", track=Track(id=10, name="Spa-Francorchamps"),
        laps=SessionLaps(count=2, session_best=session_best),
    )
    sensors = [Sensor(key="speed", label="Speed", unit="km/h", type=SensorType.CONTINUOUS,
                            encoding=DEFAULT_ENCODING)]
    return PngtSessionEntry(
        slug="test-session", rel_path="test.pngt", session=session,
        drivers=[], sensors=sensors, laps_by_driver={},
    )


@allure.story("Session mapping")
def test_session_to_api_maps_all_fields():
    result = session_to_api(_entry())
    assert result == {
        'id': "test-session",
        'name': "Test Session",
        'trackId': 10,
        'trackName': "Spa-Francorchamps",
        'date': "2024-06-01T14:32:00Z",
        'type': "Time Trial",
        'appVersion': "1.4.2",
        'gameYear': 2026,
        'formula': "F1",
        'gameVersion': "1.05",
        'sessionBest': {'driverIndex': 1, 'lapNumber': 2, 'lapTimeMs': 90000},
        'trackLengthM': 0.0,
        'sessionSlug': None,
        'playerIndex': None,
        'sectorStartsM': None,
        'ersMaxCapacityJ': None,
        'sensorManifest': [{'key': "speed", 'label': "Speed", 'unit': "km/h", 'type': "continuous"}],
    }


@allure.story("Session mapping")
def test_session_to_api_reports_the_save_viewer_slug():
    assert session_to_api(_entry(), "race-monza")['sessionSlug'] == "race-monza"


@allure.story("Session mapping")
def test_session_to_api_null_session_best():
    result = session_to_api(_entry(session_best=None))
    assert result['sessionBest'] is None


@allure.story("Driver mapping")
@allure.title("A driver with public telemetry maps to the API's driver object")
def test_driver_to_api_public_telemetry():
    """Map a driver whose telemetry is public with driver_to_api().

    Expected: every field under its API name, telemetrySettings "Public", and no isAi field."""
    driver = Driver(driver_index=1, name="VERSTAPPEN", team="RED BULL RACING",
                    car_number=1, nationality="NED", platform="PC", is_telemetry_public=True)
    assert driver_to_api(driver, 3) == {
        'index': 1, 'name': "VERSTAPPEN", 'team': "RED BULL RACING", 'carNumber': 1,
        'nationality': "NED", 'platform': "PC", 'telemetrySettings': "Public", 'position': 3,
    }
    assert 'isAi' not in driver_to_api(driver, None)


@allure.story("Driver mapping")
@allure.title("A driver with restricted telemetry maps to telemetrySettings Restricted")
def test_driver_to_api_restricted_telemetry():
    """Map a driver whose telemetry is restricted and whose platform is unknown with driver_to_api().

    Expected: telemetrySettings "Restricted" and platform None."""
    driver = Driver(driver_index=16, name="LECLERC", team="FERRARI",
                    car_number=16, nationality="MON", platform=None, is_telemetry_public=False)
    result = driver_to_api(driver, None)
    assert result['telemetrySettings'] == "Restricted"
    assert result['platform'] is None


@allure.story("Lap mapping")
@allure.title("A completed lap without coverage fields maps to the API's lap object")
def test_lap_to_api_completed_lap():
    """Map a timed, valid lap whose row has no coverage fields with lap_to_api().

    Expected: every field under its API name, the coverage fields and standingStart None, and the lap incomplete
    as "not recorded past the line"."""
    lap = LapRow(lap_number=12, lap_time_ms=75340, valid=True, tyre_compound="Soft",
                 tyre_laps=5, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=4_000_000.0,
                 num_points=100, is_good=True)
    assert lap_to_api(lap, 5000.0, is_race=False) == {
        'lapNumber': 12, 'lapTime': 75340, 'valid': True, 'tyreCompound': "Soft",
        'tyreLaps': 5, 'pitInLap': False, 'pitOutLap': False, 'ersHarvestLimitJ': 4_000_000.0, 'isGood': True,
        'sampleCount': 100, 'startDistanceM': None, 'endDistanceM': None, 'maxGapM': None, 'standingStart': None,
        'overtakeActive': None,
        'complete': False, 'incompleteReason': "not recorded past the line",
        'sectorEndsMs': None,
    }


@allure.story("Lap mapping")
@allure.title("lap_to_api() reports a lap's coverage and judges it against the track length")
def test_lap_to_api_reports_coverage_and_verdict():
    """Map a lap covering 2 m to 4379 m with lap_to_api(), on a 4381 m track and on a 6000 m one.

    Expected: the coverage fields as stored; complete on the 4381 m track, "first 4380 m only" on the longer one."""
    lap = LapRow(lap_number=3, lap_time_ms=80000, valid=True, tyre_compound="Soft",
                 tyre_laps=2, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None,
                 num_points=5000, is_good=False,
                 start_distance_m=2.0, end_distance_m=4379.0, max_gap_m=9.0)
    whole = lap_to_api(lap, 4381.0, is_race=False)
    assert (whole['complete'], whole['incompleteReason']) == (True, None)
    assert (whole['startDistanceM'], whole['endDistanceM'], whole['maxGapM']) == (2.0, 4379.0, 9.0)
    assert lap_to_api(lap, 6000.0, is_race=False)['incompleteReason'] == "first 4380 m only"


@allure.story("Lap mapping")
@allure.title("lap_to_api(): standing_start {flag}, race {is_race}, lap {lap_number} gives complete {complete}")
@pytest.mark.parametrize(("flag", "is_race", "lap_number", "complete"), [
    (True, False, 4, True),     # flagged: a red-flag restart
    (False, True, 1, False),    # the recorder missed the start lights
    (None, True, 1, True),      # a file from before the flag: a race's lap 1 starts on the grid
    (None, True, 4, False),     # ... but a restart can't be told from older files
    (None, False, 1, False),    # ... and only a race starts on the grid
])
def test_lap_to_api_standing_start(flag, is_race, lap_number, complete):
    """Map a lap recorded from 160 m to the end of a 5809 m track with lap_to_api(), with its standing_start flag
    set, cleared or absent (None, as in files from before the flag), in a race or not.

    Expected: standingStart passed through as stored. Complete when flagged, or when the flag is absent on a race's
    lap 1; otherwise "last 5650 m only"."""
    lap = LapRow(lap_number=lap_number, lap_time_ms=101300, valid=True, tyre_compound="Medium",
                 tyre_laps=0, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None,
                 num_points=6000, is_good=False,
                 start_distance_m=160.15, end_distance_m=5809.97, max_gap_m=3.08, standing_start=flag)

    result = lap_to_api(lap, 5809.0, is_race=is_race)

    assert result['standingStart'] is flag
    assert (result['complete'], result['incompleteReason']) == (complete, None if complete else "last 5650 m only")


@allure.story("Session mapping")
def test_track_length_is_the_recorded_value_or_zero():
    entry = _entry()
    assert session_to_api(entry)['trackLengthM'] == 0.0
    entry = dataclasses.replace(entry, session=dataclasses.replace(entry.session, track_length_m=4381))
    assert session_to_api(entry)['trackLengthM'] == 4381.0


@allure.story("Session mapping")
def test_session_to_api_reports_what_the_recording_knows_about_the_session():
    entry = _entry()
    session = dataclasses.replace(entry.session, player_index=21, sector_starts_m=(1897.5, 3726.9),
                                  ers_max_capacity_j=4_000_000.0)
    result = session_to_api(dataclasses.replace(entry, session=session))
    assert (result['playerIndex'], result['ersMaxCapacityJ']) == (21, 4_000_000.0)
    assert result['sectorStartsM'] == [1897.5, 3726.9]
    unset = session_to_api(entry)
    assert (unset['playerIndex'], unset['sectorStartsM'], unset['ersMaxCapacityJ']) == (None, None, None)


@allure.story("Lap mapping")
@allure.title("lap_to_api() reports a lap's sector end times when it has them")
def test_lap_to_api_reports_sector_ends():
    """Map a lap with sector end times, and the same lap without, with lap_to_api().

    Expected: sectorEndsMs lists the times, or is None."""
    lap = dataclasses.replace(_cov_lap(1, 98464, 1.0, 4998.0), sector_ends_ms=(35769, 68306))
    assert lap_to_api(lap, 5000.0, is_race=False)['sectorEndsMs'] == [35769, 68306]
    assert lap_to_api(_cov_lap(1, 98464, 1.0, 4998.0), 5000.0, is_race=False)['sectorEndsMs'] is None


@allure.story("Lap mapping")
@allure.title("An untimed out lap maps to lapTime None and is incomplete for having no time")
def test_lap_to_api_out_lap_no_time():
    """Map an invalid, fully recorded out lap with no lap time with lap_to_api().

    Expected: lapTime None, valid False, and incompleteReason "no lap time"."""
    lap = LapRow(lap_number=1, lap_time_ms=None, valid=False, tyre_compound="Medium",
                 tyre_laps=1, pit_in_lap=False, pit_out_lap=True, ers_harvest_limit_j=None,
                 num_points=50, is_good=False, start_distance_m=1.0, end_distance_m=4998.0, max_gap_m=9.0)
    result = lap_to_api(lap, 5000.0, is_race=False)
    assert result['lapTime'] is None
    assert result['incompleteReason'] == "no lap time"
    assert result['valid'] is False


@allure.story("Rename request")
def test_rename_session_request_accepts_valid_name():
    request = RenameSessionRequest.model_validate({"name": "League Race Night"})
    assert request.name == "League Race Night"


@allure.story("Rename request")
def test_rename_session_request_rejects_empty_name():
    with pytest.raises(ValidationError):
        RenameSessionRequest.model_validate({"name": ""})


@allure.story("Rename request")
def test_rename_session_request_rejects_whitespace_only_name():
    """min_length=1 alone wouldn't catch this -- a single space has length 1."""
    with pytest.raises(ValidationError):
        RenameSessionRequest.model_validate({"name": "   "})


@allure.story("Rename request")
def test_rename_session_request_rejects_over_length_name():
    with pytest.raises(ValidationError):
        RenameSessionRequest.model_validate({"name": "x" * 256})


@allure.story("Rename request")
def test_rename_session_request_accepts_name_at_length_limit():
    request = RenameSessionRequest.model_validate({"name": "x" * 255})
    assert len(request.name) == 255


@allure.story("Rename request")
def test_rename_session_request_rejects_non_dict_body():
    """A malformed/missing JSON body (server.request.get_json(silent=True) returns
    None) must fail validation, not raise an unrelated AttributeError."""
    with pytest.raises(ValidationError):
        RenameSessionRequest.model_validate(None)


@allure.story("Error envelope")
def test_api_error_envelope_shape():
    result = api_error('SESSION_NOT_FOUND', 'Unknown session id: foo')
    assert result == {
        'error': {'code': 'SESSION_NOT_FOUND', 'message': 'Unknown session id: foo'},
    }


def _cov_lap(number, time_ms, start, end, valid=True, pit_in=False, pit_out=False, compound="Soft"):
    return LapRow(lap_number=number, lap_time_ms=time_ms, valid=valid, tyre_compound=compound,
                     tyre_laps=number, pit_in_lap=pit_in, pit_out_lap=pit_out, ers_harvest_limit_j=None,
                     num_points=100, is_good=False, start_distance_m=start, end_distance_m=end, max_gap_m=3.0)


def _summary_entry(session_type="race"):
    base = _entry()
    session = dataclasses.replace(base.session, session_type=session_type, track_length_m=5000)
    public = Driver(driver_index=1, name="A", team="T", car_number=1, nationality=None,
                          platform=None, is_telemetry_public=True)
    restricted = dataclasses.replace(public, driver_index=2, name="B", is_telemetry_public=False)
    laps = [
        _cov_lap(1, 95000, 240.0, 4998.0),          # race lap 1, no flag (older file): complete from the grid
        _cov_lap(2, 90000, 1.0, 4998.0),            # eligible, best
        _cov_lap(3, 89000, 1.0, 4998.0, valid=False),
        _cov_lap(4, 88000, 1.0, 4998.0, pit_in=True),
        _cov_lap(5, 85000, 2000.0, 4998.0),         # faster but incomplete (starts late)
    ]
    return dataclasses.replace(base, session=session, drivers=[public, restricted],
                               laps_by_driver={1: laps, 2: []})


@allure.story("Session summary")
def test_session_summary_picks_the_best_eligible_lap_and_the_faster_partial():
    summary = session_summary_to_api(_summary_entry(), "race-save")
    assert summary['sessionSlug'] == "race-save"
    assert summary['trackLengthM'] == 5000.0
    assert summary['completeLapCount'] == 4   # laps 1 to 4 are whole, whatever their flags
    [driver] = summary['drivers']             # restricted driver omitted
    assert driver['best'] == {'lapNumber': 2, 'lapTime': 90000, 'tyreCompound': "Soft"}
    assert driver['fasterIncomplete'] == {
        'lapNumber': 5, 'lapTime': 85000, 'tyreCompound': "Soft", 'reason': "last 3000 m only"}


@allure.story("Session summary")
def test_session_summary_race_lap_one_is_not_a_best_but_other_types_allow_it():
    laps = [_cov_lap(1, 80000, 1.0, 4998.0), _cov_lap(2, 90000, 1.0, 4998.0)]
    race = dataclasses.replace(_summary_entry(), laps_by_driver={1: laps})
    quali = dataclasses.replace(_summary_entry("qualifying"), laps_by_driver={1: laps})
    assert session_summary_to_api(race)['drivers'][0]['best']['lapNumber'] == 2
    assert session_summary_to_api(quali)['drivers'][0]['best']['lapNumber'] == 1


@allure.story("Driver mapping")
def test_laps_by_driver_to_api_keys_every_driver_by_index():
    result = laps_by_driver_to_api(_summary_entry())
    assert set(result) == {"1", "2"}
    assert [lap['lapNumber'] for lap in result["1"]] == [1, 2, 3, 4, 5]
    assert result["2"] == []
    assert result["1"][0]['complete'] is True   # race lap 1 from an older file starts on the grid


@allure.story("Session summary")
def test_session_summary_carries_the_player_index():
    entry = _summary_entry()
    entry = dataclasses.replace(entry, session=dataclasses.replace(entry.session, player_index=7))
    assert session_summary_to_api(entry, "race-save")['playerIndex'] == 7

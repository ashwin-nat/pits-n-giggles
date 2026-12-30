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

"""lib.file_discovery: the generic multi-handler registry engine itself, independent
of any real file format. Two synthetic handler types (not pngt/JSON) stand in for
"two registered file types sharing one directory walk" -- the scenario
apps/web/pngt_discovery.py's own tests don't exercise, since they only ever register
one handler via the build_pngt_session_list() convenience wrapper.
"""

import asyncio
import dataclasses
import gzip
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import allure
import msgspec
import pytest

from lib.event_counter import EventCounter
from lib.file_discovery import (PARSE_TIME_STATS, WAIT_TIME_STATS, DiscoveryConfig,
                                discover_all, parse_in_thread, watch_filter)
from lib.logger import PngLogger

pytestmark = [allure.epic("Web app"), allure.feature("File discovery")]

logging.setLoggerClass(PngLogger)


def _logger() -> PngLogger:
    return logging.getLogger("test_file_discovery")


@dataclass(frozen=True)
class _Entry:
    rel_path: str
    content: str


def _make_handler(glob: str, cache_filename: str) -> DiscoveryConfig:
    def _parse(path: Path) -> str:
        return path.read_text(encoding='utf-8')

    def _make_entry(rel_path: str, parsed: str, _previous: Optional[_Entry]) -> _Entry:
        return _Entry(rel_path=rel_path, content=parsed)

    def _to_cache_dict(entry: _Entry) -> Dict[str, Any]:
        return {'content': entry.content}

    def _from_cache_dict(rel_path: str, raw: Dict[str, Any]) -> _Entry:
        return _Entry(rel_path=rel_path, content=raw['content'])

    return DiscoveryConfig[_Entry](
        glob=glob,
        cache_filename=cache_filename,
        parse=_parse,
        make_entry=_make_entry,
        to_cache_dict=_to_cache_dict,
        from_cache_dict=_from_cache_dict,
        sort_key=lambda e: e.rel_path,
    )


def _counting(handler: DiscoveryConfig, calls: list) -> DiscoveryConfig:
    """The handler, with each parse() recorded in `calls`."""
    original = handler.parse

    def _parse(path: Path) -> str:
        calls.append(path)
        return original(path)

    return dataclasses.replace(handler, parse=_parse)


async def _run_all(session_dir: Path, handlers, stats: Optional[EventCounter] = None):
    """Drain discover_all(); return {handler_index: final_entries_list}."""
    by_index = {id(h): i for i, h in enumerate(handlers)}
    results = {i: [] for i in range(len(handlers))}
    async for handler, entries in discover_all(session_dir, _logger(), "0.0.1-test", handlers, stats or EventCounter()):
        results[by_index[id(handler)]] = entries
    return results


@allure.story("Handlers")
async def test_two_handlers_dispatch_independently(tmp_path):
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')
    (tmp_path / "b.beta").write_text("beta-content", encoding='utf-8')

    alpha = _make_handler("*.alpha", ".cache_alpha.json.gz")
    beta = _make_handler("*.beta", ".cache_beta.json.gz")

    results = await _run_all(tmp_path, [alpha, beta])

    assert [e.rel_path for e in results[0]] == ["a.alpha"]
    assert [e.rel_path for e in results[1]] == ["b.beta"]
    assert results[0][0].content == "alpha-content"
    assert results[1][0].content == "beta-content"


@allure.story("Handlers")
async def test_unmatched_file_is_ignored(tmp_path):
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')
    (tmp_path / "c.gamma").write_text("unmatched", encoding='utf-8')

    alpha = _make_handler("*.alpha", ".cache_alpha.json.gz")
    results = await _run_all(tmp_path, [alpha])

    assert [e.rel_path for e in results[0]] == ["a.alpha"]


@allure.story("Handlers")
async def test_each_handler_gets_its_own_cache_file(tmp_path):
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')
    (tmp_path / "b.beta").write_text("beta-content", encoding='utf-8')

    alpha = _make_handler("*.alpha", ".cache_alpha.json.gz")
    beta = _make_handler("*.beta", ".cache_beta.json.gz")
    await _run_all(tmp_path, [alpha, beta])

    assert (tmp_path / ".cache_alpha.json.gz").exists()
    assert (tmp_path / ".cache_beta.json.gz").exists()


@allure.story("Handlers")
async def test_overlapping_glob_resolves_to_first_registered(tmp_path, caplog):
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')

    first = _make_handler("*.alpha", ".cache_first.json.gz")
    second = _make_handler("a.*", ".cache_second.json.gz")  # also matches a.alpha

    with caplog.at_level("WARNING"):
        results = await _run_all(tmp_path, [first, second])

    assert [e.rel_path for e in results[0]] == ["a.alpha"]
    assert results[1] == []
    assert any("multiple registered globs" in r.message for r in caplog.records)


@allure.story("Handlers")
async def test_missing_session_dir_yields_nothing(tmp_path):
    alpha = _make_handler("*.alpha", ".cache_alpha.json.gz")
    results = await _run_all(tmp_path / "does-not-exist", [alpha])
    assert results[0] == []


@pytest.mark.parametrize("path, expected", [
    ("/s/race.json", True),
    ("/s/sub/race.json", True),
    ("/s/.png_session_cache.json.gz", False),
    ("/s/.png_pngt_cache.json.gz", False),
    ("/s/desktop.ini", False),
    ("/s/race.json.tmp", False),
    ("/s/race.pngt", False),
    ("/s/.hidden.json", False),
])
@allure.story("Watch filter")
def test_watch_filter_json(path, expected):
    assert watch_filter('.json')(None, path) is expected


@allure.story("Watch filter")
def test_watch_filter_include_hidden():
    accept = watch_filter('.gz', exclude_hidden=False)
    assert accept(None, "/s/.png_session_cache.json.gz") is True
    assert accept(None, "/s/race.json") is False


@allure.title("A cached entry that no longer loads is re-parsed, not raised")
@allure.story("Caching")
async def test_unloadable_cache_entry_is_reparsed(tmp_path):
    """An unchanged file whose cached entry lacks a field from_cache_dict() needs (a cache written
    before the entry gained it) is parsed again, and the scan returns the fresh entry instead of failing."""
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')
    await _run_all(tmp_path, [_make_handler("*.alpha", ".cache_alpha.json.gz")])

    cache_path = tmp_path / ".cache_alpha.json.gz"
    cache = msgspec.json.decode(gzip.decompress(cache_path.read_bytes()))
    del cache["a.alpha"]["data"]["content"]
    cache_path.write_bytes(gzip.compress(msgspec.json.encode(cache)))

    calls = []
    results = await _run_all(tmp_path, [_counting(_make_handler("*.alpha", ".cache_alpha.json.gz"), calls)])

    assert [e.content for e in results[0]] == ["alpha-content"]
    assert len(calls) == 1


@allure.title("An unchanged file with a loadable cache entry is not parsed again")
@allure.story("Caching")
async def test_unchanged_file_is_served_from_cache(tmp_path):
    """A second scan of an unchanged file returns its cached entry without calling parse()."""
    (tmp_path / "a.alpha").write_text("alpha-content", encoding='utf-8')
    await _run_all(tmp_path, [_make_handler("*.alpha", ".cache_alpha.json.gz")])

    calls = []
    results = await _run_all(tmp_path, [_counting(_make_handler("*.alpha", ".cache_alpha.json.gz"), calls)])

    assert [e.content for e in results[0]] == ["alpha-content"]
    assert calls == []


@allure.story("Parse times")
@allure.title("Each handler's parse times go into the stats, and cached files add none")
async def test_parse_times_go_into_stats(tmp_path):
    """Scans three .foo files and one .bar file, each type with its own handler, then scans again unchanged.

    Expected: a count of 3 and 1 under the handlers' cache filenames, each naming one of its files as the slowest. The
    second scan changes nothing."""
    names = {"a.foo", "b.foo", "c.foo"}
    for name in names | {"d.bar"}:
        (tmp_path / name).write_text("x", encoding="utf-8")
    handlers = [_make_handler("*.foo", ".foo.gz"), _make_handler("*.bar", ".bar.gz")]
    stats = EventCounter()

    await _run_all(tmp_path, handlers, stats)
    first = stats.get_stats()
    await _run_all(tmp_path, handlers, stats)

    times = first[PARSE_TIME_STATS]
    assert {key: stat["count"] for key, stat in times.items()} == {".foo.gz": 3, ".bar.gz": 1}
    assert times[".foo.gz"]["max_label"] in names
    assert times[".bar.gz"]["max_label"] == "d.bar"
    assert stats.get_stats() == first


@allure.story("Parse times")
@allure.title("Waiting for a thread is counted apart from parsing")
async def test_parse_in_thread_separates_waiting_from_parsing():
    """Submits two parses that each sleep 200 ms to a pool with one thread, so the second queues behind the first.

    Expected: neither parse time includes the waiting. The second file has the longest wait, at least as long as the
    first's parse."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
    slept_ns = []

    def _parse(path: Path) -> str:
        start_ns = time.perf_counter_ns()
        time.sleep(0.2)
        slept_ns.append(time.perf_counter_ns() - start_ns)
        return path.name

    stats = EventCounter()
    results = await asyncio.gather(*(
        parse_in_thread(stats, "cache", name, _parse, Path(name)) for name in ("first", "second")))

    parse, wait = (stats.get_stats()[category]["cache"] for category in (PARSE_TIME_STATS, WAIT_TIME_STATS))
    assert results == ["first", "second"]
    assert parse["count"] == wait["count"] == 2
    assert parse["max_ns"] - max(slept_ns) < 100_000_000
    assert wait["max_label"] == "second"
    assert wait["max_ns"] >= slept_ns[0]


@allure.story("Parse times")
@allure.title("A parse that raises records no times")
async def test_failed_parse_records_nothing():
    """Runs a parse that raises ValueError.

    Expected: the error reaches the caller, and the stats stay empty."""
    def _parse(_path: Path) -> None:
        raise ValueError("bad file")

    stats = EventCounter()
    with pytest.raises(ValueError, match="bad file"):
        await parse_in_thread(stats, "cache", "bad", _parse, Path("bad"))
    assert stats.get_stats() == {}

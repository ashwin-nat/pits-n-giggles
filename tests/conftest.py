import inspect
import os
from pathlib import Path

import allure
import pytest
from allure_commons.logger import AllureFileLogger
from allure_commons.types import LabelType
from hypothesis import Phase
from hypothesis import settings as hypothesis_settings

# Seed derived from each test and no example database, so a failure reproduces on every run and machine.
# No shrinking: a failure reports its first example at once. Pass --hypothesis-profile png-shrink to minimise it
hypothesis_settings.register_profile("png", max_examples=50, deadline=None, database=None, derandomize=True,
                                     phases=[Phase.explicit, Phase.generate])
hypothesis_settings.register_profile("png-shrink", hypothesis_settings.get_profile("png"),
                                     phases=[Phase.explicit, Phase.generate, Phase.shrink])
hypothesis_settings.load_profile("png")

# Fixture setup/teardown files are most of the results and of `allure generate` time, so don't write them
AllureFileLogger.report_container = lambda self, container: None

# tests_wdt.py conflicts with the tests_wdt/ package (same base name).
# The package supersedes the file; exclude the file so pytest doesn't choke.
collect_ignore = ["tests_wdt.py"]


def pytest_configure(config):
    # VS Code's pytest extension communicates results via a named pipe that
    # xdist worker subprocesses cannot reach. Disable xdist when that pipe is
    # present so the beaker UI works correctly.
    if os.environ.get("TEST_RUN_PIPE"):
        config.option.numprocesses = 0
        config.option.dist = "no"


def pytest_collection_modifyitems(items):
    # Under xdist (--dist=loadgroup), all serial-marked tests share one group
    # so they land on the same worker and run sequentially. Tests without the
    # mark distribute freely across workers.
    for item in items:
        if item.get_closest_marker("serial"):
            item.add_marker(pytest.mark.xdist_group(name="serial"))


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session):
    # The report tree groups by epic > feature > story. Each level a test doesn't set falls back to folder > file > class
    tests_dir = Path(__file__).parent
    # A label, not a parameter: parameters feed Allure's history id, so a new seed each run would break the trends
    seed = session.config.getoption("randomly_seed") if session.config.pluginmanager.hasplugin("randomly") else None
    for item in session.items:
        if seed is not None:
            item.add_marker(allure.label("seed", str(seed)))
        labelled = {mark.kwargs.get("label_type") for mark in item.iter_markers(name="allure_label")}
        if LabelType.EPIC not in labelled:
            folder = item.path.parent.relative_to(tests_dir).as_posix()
            item.add_marker(allure.epic(folder if folder != "." else "tests"))
        if LabelType.FEATURE not in labelled:
            item.add_marker(allure.feature(item.path.name))
        if LabelType.STORY not in labelled and item.cls is not None:
            item.add_marker(allure.story(item.cls.__name__))

        # The docstring is the report's description. Dedented: Markdown renders its source indent as a code block
        doc = getattr(getattr(item, "function", None), "__doc__", None)
        if doc and item.get_closest_marker("allure_description") is None:
            item.add_marker(allure.description(inspect.cleandoc(doc)))


def pytest_terminal_summary(terminalreporter, config):
    # pytest-randomly seeds random per test from this run seed; -q hides its header line, so repeat it here
    if config.pluginmanager.hasplugin("randomly"):
        terminalreporter.write_line(f"Rerun with --randomly-seed={config.getoption('randomly_seed')}")

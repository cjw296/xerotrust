import logging
from contextlib import chdir
from datetime import datetime
from os import getpid
from pathlib import Path
from time import sleep
from typing import Any, Callable, Iterator
from unittest.mock import Mock

import pytest
from click.testing import CliRunner
from testfixtures import (
    LogCapture,
    LoggingSource,
    ShouldRaise,
    TempDir,
    mock_datetime,
    replace_in_module,
)

from xerotrust import client, export, http, main
from xerotrust.authentication import credentials_from_file

from .helpers import (
    FORMATS,
    SAMPLE_CREDENTIALS,
    TENANT,
    XERO_CONNECTIONS_URL,
    FileChecker,
    Scenario,
    check,
)


@pytest.fixture()
def check_files(tmp_path: Path) -> FileChecker:
    return FileChecker(tmp_path)


@pytest.fixture()
def temp_dir(tmp_path: Path) -> Iterator[TempDir]:
    with TempDir(tmp_path, formats=FORMATS) as d:
        yield d


@pytest.fixture()
def mock_credentials_from_file() -> Iterator[Mock]:
    mock = Mock(spec=credentials_from_file)
    mock.return_value = SAMPLE_CREDENTIALS
    with replace_in_module(credentials_from_file, mock, module=main):
        yield mock


@pytest.fixture()
def sleeper() -> Iterator[Mock]:
    mock = Mock(spec=sleep)
    with (
        replace_in_module(sleep, mock, module=client),
        replace_in_module(sleep, mock, module=http),
    ):
        yield mock


@pytest.fixture(autouse=True)
def fixed_marker_details() -> Iterator[None]:
    with (
        replace_in_module(datetime, mock_datetime(2026, 12, 2, 10, 15, delta=0), module=export),
        replace_in_module(getpid, lambda: 1234, module=export),
    ):
        yield


@pytest.fixture()
def tenant(temp_dir: TempDir) -> TempDir:
    # tenant.json is rewritten on every run and plays no part in what scenarios check:
    return TempDir(temp_dir.makedir('Tenant 1'), formats=FORMATS, ignore=[r'^tenant\.json$'])


@pytest.fixture()
def run_scenario(
    temp_dir: TempDir, tenant: TempDir, pook: Any, mock_credentials_from_file: Mock
) -> Callable[[Scenario], None]:
    def run(scenario: Scenario) -> None:
        for name, content in scenario.initial_files.items():
            tenant.dump(name, content)
        pook.get(XERO_CONNECTIONS_URL, reply=200, response_json=[TENANT])
        for request in scenario.xero:
            request.mock(pook)

        with LogCapture(LoggingSource(level=logging.WARNING)) as logs:
            # Run from the temporary directory so paths in messages are predictable:
            with chdir(temp_dir.path), ShouldRaise(scenario.expected_exception):
                CliRunner().invoke(
                    main.cli,
                    ['--auth', '.', 'export', '--path', '.', *scenario.args],
                    catch_exceptions=False,
                    standalone_mode=False,
                )
            logs.check(*scenario.expected_logging)

        check(tenant, scenario.expected_files)

    return run

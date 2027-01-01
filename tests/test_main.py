"""Tests for functionality shared across all CLI commands."""

import logging
from importlib.metadata import version
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import Mock

import pytest
from testfixtures import Replacer, compare

from xerotrust import main
from xerotrust.authentication import credentials_from_file
from xerotrust.transform import show

from .helpers import SAMPLE_CREDENTIALS, add_tenants_response, run_cli


class TestLogLevel:
    @pytest.fixture(autouse=True)
    def mocks(self, pook: Any) -> Iterator[Mock]:
        add_tenants_response(pook)
        mocks_ = Mock()
        mocks_.basicConfig = Mock(spec=logging.basicConfig)
        mocks_.credentials_from_file = Mock(
            spec=credentials_from_file, return_value=SAMPLE_CREDENTIALS
        )
        mocks_.show = Mock(spec=show)
        with Replacer() as replace:
            replace.in_module(logging.basicConfig, mocks_.basicConfig)
            replace.in_module(credentials_from_file, mocks_.credentials_from_file, module=main)
            replace.in_module(show, mocks_.show, module=main)
            yield mocks_

    def test_log_level_option(self, tmp_path: Path, mocks: Mock) -> None:
        run_cli(tmp_path, "--log-level", "DEBUG", "tenants")
        mocks.basicConfig.assert_called_once_with(level=logging.DEBUG)

    def test_log_level_shorthand(self, tmp_path: Path, mocks: Mock) -> None:
        run_cli(tmp_path, "-l", "WARNING", "tenants")
        mocks.basicConfig.assert_called_once_with(level=logging.WARNING)


def test_version(tmp_path: Path) -> None:
    result = run_cli(tmp_path, "--version")
    compare(result.output, expected=f"xerotrust, version {version('xerotrust')}\n")

from collections.abc import Iterator
from operator import attrgetter
from pathlib import Path
from time import sleep
from typing import Any, Callable
from unittest.mock import Mock, call

import pytest
from testfixtures import ShouldRaise, compare, replace_in_module

from xerotrust import client
from xerotrust.client import XeroClient
from xerotrust.exceptions import RateLimitDeferred

from .helpers import (
    SAMPLE_CREDENTIALS,
    TENANT,
    XERO_CONNECTIONS_URL,
    Get,
    Scenario,
    add_tenants_response,
    daily_limit,
    marker,
    minute_limit,
    run_cli,
    size,
    with_note,
)

# The example Xero gives for the daily limit, a little over nine hours:
UNTIL_DAILY_RESET = 33155


@pytest.fixture(autouse=True)
def sleeper() -> Iterator[Mock]:
    mock = Mock(spec=sleep)
    with replace_in_module(sleep, mock, module=client):
        yield mock


@pytest.mark.parametrize(
    'max_wait, headers',
    [
        pytest.param(120, minute_limit(24), id='minute limit under maximum'),
        pytest.param(24, minute_limit(24), id='minute limit at maximum'),
        pytest.param(0, minute_limit(0), id='no wait needed'),
        pytest.param(None, minute_limit(24), id='minute limit without maximum'),
        pytest.param(120, daily_limit(90), id='daily limit about to reset'),
        pytest.param(None, daily_limit(UNTIL_DAILY_RESET), id='daily limit without maximum'),
    ],
)
def test_waits(pook: Any, sleeper: Mock, max_wait: int | None, headers: dict[str, str]) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=429, response_headers=headers)
    add_tenants_response(pook, [TENANT])
    compare(XeroClient(SAMPLE_CREDENTIALS, max_wait).tenants(), expected=[TENANT])
    compare(sleeper.mock_calls, expected=[call(int(headers['Retry-After']))])


def test_maximum_applies_to_each_wait(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=429, times=6, response_headers=minute_limit(60))
    add_tenants_response(pook, [TENANT])
    compare(XeroClient(SAMPLE_CREDENTIALS, max_wait=60).tenants(), expected=[TENANT])
    compare(sleeper.mock_calls, expected=[call(60)] * 6)


@pytest.mark.parametrize(
    'max_wait, headers, seconds',
    [
        pytest.param(23, minute_limit(24), 24, id='minute limit'),
        pytest.param(120, daily_limit(UNTIL_DAILY_RESET), UNTIL_DAILY_RESET, id='daily limit'),
    ],
)
def test_wait_over_maximum(
    pook: Any, sleeper: Mock, max_wait: int, headers: dict[str, str], seconds: int
) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=429, response_headers=headers)
    with ShouldRaise(RateLimitDeferred(seconds)):
        XeroClient(SAMPLE_CREDENTIALS, max_wait).tenants()
    compare(sleeper.mock_calls, expected=[])


@pytest.mark.usefixtures('mock_credentials_from_file')
def test_export_output_when_daily_limit_reached(tmp_path: Path, pook: Any, sleeper: Mock) -> None:
    add_tenants_response(pook, [TENANT])
    Get('Accounts', rate_limit=daily_limit(UNTIL_DAILY_RESET)).mock(pook)
    result = run_cli(
        tmp_path,
        'export',
        'accounts',
        '--path',
        str(tmp_path),
        '--rate-limit-max-wait',
        '120',
        expected_return_code=75,
    )
    compare(
        result.output,
        expected=(
            'Error: Rate limit exceeded, try again in 33155 seconds\nwhile exporting \'Accounts\'\n'
        ),
    )
    compare(sleeper.mock_calls, expected=[])


def deferred(endpoint: str) -> RateLimitDeferred:
    return with_note(RateLimitDeferred(UNTIL_DAILY_RESET), f'while exporting {endpoint!r}')


def account(number: int) -> dict[str, Any]:
    return {'Name': f'Account {number}', 'UpdatedDateUTC': f'2023-03-0{number}T00:00:00+00:00'}


def journal(number: int) -> dict[str, Any]:
    return {'JournalNumber': number, 'JournalDate': f'2023-03-0{number}T00:00:00+00:00'}


def transaction(number: int) -> dict[str, Any]:
    date = f'2023-03-0{number}T00:00:00+00:00'
    return {'BankTransactionID': f'transaction-{number}', 'Date': date, 'UpdatedDateUTC': date}


def updated(number: int) -> dict[str, Any]:
    return {'UpdatedDateUTC': f'2023-03-0{number}T00:00:00+00:00'}


def get_transactions(page: int, **response: Any) -> Get:
    return Get(
        'BankTransactions',
        params={'page': str(page), 'pageSize': '1000'},
        headers={'If-Modified-Since': 'Wed, 01 Mar 2023 00:00:00 GMT'},
        **response,
    )


@pytest.mark.parametrize(
    'scenario',
    [
        Scenario(
            'journals update stopped on the second page leaves a marker to roll back from',
            args=['--update', '--rate-limit-max-wait', '120', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal(1)],
                'latest.json': {'Journals': journal(1)},
            },
            xero=[
                Get('Journals', params={'offset': '1'}, returns=[journal(2)]),
                Get('Journals', params={'offset': '2'}, rate_limit=daily_limit(UNTIL_DAILY_RESET)),
            ],
            expected_exception=deferred('Journals'),
            expected_files={
                'journals-2023-03.jsonl': [journal(1), journal(2)],
                'latest.json': {'Journals': journal(1)},  # unchanged
                'exporting.json': marker(
                    'Journals',
                    'update',
                    journal(1),
                    lengths={'journals-2023-03.jsonl': size(journal(1))},
                ),
            },
        ),
        Scenario(
            'bank transactions update stopped on the second page leaves a marker to roll back from',
            args=['--update', '--rate-limit-max-wait', '120', 'banktransactions'],
            initial_files={
                'transactions-2023-03.jsonl': [transaction(1)],
                'latest.json': {'BankTransactions': updated(1)},
            },
            xero=[
                get_transactions(page=1, returns=[transaction(2)]),
                get_transactions(page=2, rate_limit=daily_limit(UNTIL_DAILY_RESET)),
            ],
            expected_exception=deferred('BankTransactions'),
            expected_files={
                'transactions-2023-03.jsonl': [transaction(1), transaction(2)],
                'latest.json': {'BankTransactions': updated(1)},  # unchanged
                'exporting.json': marker(
                    'BankTransactions',
                    'update',
                    updated(1),
                    lengths={'transactions-2023-03.jsonl': size(transaction(1))},
                ),
            },
        ),
        Scenario(
            'full export stopped leaves a marker to start again from',
            args=['--rate-limit-max-wait', '120', 'accounts'],
            initial_files={
                'accounts.jsonl': [account(1)],
                'latest.json': {'Accounts': updated(1)},
            },
            xero=[Get('Accounts', rate_limit=daily_limit(UNTIL_DAILY_RESET))],
            expected_exception=deferred('Accounts'),
            expected_files={
                'accounts.jsonl': [account(1)],
                'latest.json': {'Accounts': updated(1)},  # unchanged
                'exporting.json': marker('Accounts', 'full', updated(1)),
            },
        ),
    ],
    ids=attrgetter('id'),
)
def test_export(scenario: Scenario, run_scenario: Callable[[Scenario], None]) -> None:
    # The recovery tests cover what the next run does with what is left behind.
    run_scenario(scenario)

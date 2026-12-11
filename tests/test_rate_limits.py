from pathlib import Path
from time import sleep
from typing import Any
from unittest.mock import Mock, call

import pytest
from requests import Response
from testfixtures import TempDir, compare, replace_in_module
from xero.exceptions import XeroRateLimitExceeded

from xerotrust import export
from xerotrust.exceptions import RateLimitDeferred

from .helpers import TENANT, XERO_API_URL, Get, add_tenants_response, check, marker, run_cli


pytestmark = pytest.mark.usefixtures('mock_credentials_from_file')


@pytest.mark.parametrize(
    'headers',
    [
        {'Retry-After': '12577'},
        {'Retry-After': '60', 'X-DayLimit-Remaining': '0'},
        {'Retry-After': '60', 'X-Rate-Limit-Problem': ' DAY '},
    ],
)
def test_daily_or_long_wait_exits_without_sleeping(
    tmp_path: Path, pook: Any, headers: dict[str, str]
) -> None:
    add_tenants_response(pook, [TENANT])
    pook.get(f'{XERO_API_URL}/Accounts', reply=429, response_headers=headers)
    with replace_in_module(
        sleep, Mock(side_effect=AssertionError('Unexpected sleep')), module=export
    ):
        result = run_cli(
            tmp_path, 'export', 'accounts', '--path', str(tmp_path), expected_return_code=75
        )
    compare(
        expected=f'Error: Accounts: Rate limit reached. Retry in at least {headers["Retry-After"]} seconds. Export incomplete.\n',
        actual=result.output,
    )


@pytest.mark.parametrize(
    'endpoint',
    ['Accounts', 'Invoices', 'CreditNotes', 'ManualJournals', 'Journals', 'BankTransactions'],
)
def test_custom_wait_reaches_each_exporter(tmp_path: Path, pook: Any, endpoint: str) -> None:
    add_tenants_response(pook, [TENANT])
    pook.get(f'{XERO_API_URL}/{endpoint}', reply=429, response_headers={'Retry-After': '2'})
    with replace_in_module(
        sleep, Mock(side_effect=AssertionError('Unexpected sleep')), module=export
    ):
        result = run_cli(
            tmp_path,
            'export',
            endpoint,
            '--path',
            str(tmp_path),
            '--rate-limit-max-wait',
            '1',
            expected_return_code=75,
        )
    compare(
        expected=f'Error: {endpoint}: Rate limit reached. Retry in at least 2 seconds. Export incomplete.\n',
        actual=result.output,
    )


@pytest.mark.parametrize('seconds', [0, 120, 200])
def test_repeated_waits_at_limit_retry_in_full(tmp_path: Path, pook: Any, seconds: int) -> None:
    add_tenants_response(pook, [TENANT])
    pook.get(
        f'{XERO_API_URL}/Accounts',
        reply=429,
        times=6,
        response_headers={'Retry-After': str(seconds), 'X-Rate-Limit-Problem': 'minute'},
    )
    Get('Accounts').mock(pook)
    sleeper = Mock()
    with replace_in_module(sleep, sleeper, module=export):
        run_cli(
            tmp_path,
            'export',
            'accounts',
            '--path',
            str(tmp_path),
            '--rate-limit-max-wait',
            str(seconds),
        )
    compare(expected=[call(seconds)] * 6, actual=sleeper.call_args_list)


def test_deferral_on_second_journal_page_can_resume(
    tmp_path: Path, temp_dir: TempDir, pook: Any
) -> None:
    original = {'JournalNumber': 1, 'JournalDate': '2023-01-01T00:00:00+00:00'}
    new = dict(original, JournalNumber=2)
    path = 'Tenant 1/journals.jsonl'
    temp_dir.dump(path, [original])
    temp_dir.dump('Tenant 1/latest.json', {'Journals': original})
    size = (tmp_path / path).stat().st_size
    args = ('export', 'journals', '--split', 'none', '--update', '--path', str(tmp_path))
    add_tenants_response(pook, [TENANT])
    page = Get('Journals', params={'offset': '1'}, returns=[new])
    page.mock(pook)
    pook.get(
        f'{XERO_API_URL}/Journals',
        params={'offset': '2'},
        reply=429,
        response_headers={'Retry-After': '300'},
    )
    with replace_in_module(
        sleep, Mock(side_effect=AssertionError('Unexpected sleep')), module=export
    ):
        run_cli(tmp_path, *args, expected_return_code=75)
    check(
        temp_dir,
        {
            'Tenant 1/tenant.json': TENANT,
            path: [original, new],
            'Tenant 1/latest.json': {'Journals': original},
            'Tenant 1/exporting.json': marker(
                'Journals', 'update', original, {'journals.jsonl': size}
            ),
        },
    )
    add_tenants_response(pook, [TENANT])
    page.mock(pook)
    Get('Journals', params={'offset': '2'}).mock(pook)
    run_cli(tmp_path, *args)
    check(
        temp_dir,
        {
            'Tenant 1/tenant.json': TENANT,
            path: [original, new],
            'Tenant 1/latest.json': {'Journals': new},
        },
    )


@pytest.mark.parametrize(
    'headers,expected',
    [({}, KeyError), ({'Retry-After': 'invalid'}, ValueError), ({'Retry-After': '-1'}, ValueError)],
)
def test_malformed_delays_remain_errors(headers: dict[str, str], expected: type[Exception]) -> None:
    response = Response()
    response.headers.update(headers)
    manager = Mock()
    manager.all.side_effect = XeroRateLimitExceeded(response, {})
    with pytest.raises(expected):
        list(export.Export().items(manager, None))


def test_python_caller_can_set_wait_limit() -> None:
    response = Response()
    response.headers['Retry-After'] = '2'
    manager = Mock()
    manager.all.side_effect = XeroRateLimitExceeded(response, {})
    with pytest.raises(RateLimitDeferred) as error:
        list(export.Export().items(manager, None, max_wait=1))
    compare(
        expected='Rate limit reached. Retry in at least 2 seconds. Export incomplete.',
        actual=error.value.format_message(),
    )
    with pytest.raises(ValueError, match='max_wait must be nonnegative'):
        list(export.Export().items(manager, None, max_wait=-1))

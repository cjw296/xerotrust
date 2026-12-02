from operator import attrgetter
from typing import Any, Callable

import pytest
from click import Abort

from xerotrust.export import EXPORTS

from .helpers import Get, Scenario, marker

# Any endpoint that is always exported in full, isn't paged and records UpdatedDateUTC:
ENDPOINT = 'Accounts'
FILE = EXPORTS[ENDPOINT].file_name
assert FILE is not None


def row(number: int, updated: str) -> dict[str, Any]:
    return {'Name': f'{ENDPOINT} {number}', 'UpdatedDateUTC': f'{updated}T00:00:00+00:00'}


def cursor(updated: str) -> dict[str, Any]:
    return {'UpdatedDateUTC': f'{updated}T00:00:00+00:00'}


@pytest.mark.parametrize(
    'scenario',
    [
        Scenario(
            'update rewrites the file',
            initial_files={
                FILE: [row(1, '2022-01-01')],
                'latest.json': {ENDPOINT: cursor('2022-01-01')},
            },
            args=['--update', ENDPOINT.lower()],
            xero=[Get(ENDPOINT, returns=[row(1, '2023-01-01'), row(2, '2023-02-01')])],
            expected_files={
                FILE: [row(1, '2023-01-01'), row(2, '2023-02-01')],  # replaced, not appended
                'latest.json': {ENDPOINT: cursor('2023-02-01')},
            },
        ),
        Scenario(
            'export interrupted leaves a marker to start again from',
            initial_files={
                FILE: [row(1, '2022-01-01')],
                'latest.json': {ENDPOINT: cursor('2022-01-01')},
            },
            args=['--update', ENDPOINT.lower()],
            xero=[Get(ENDPOINT, raises=KeyboardInterrupt())],
            expected_exception=Abort(),
            expected_files={
                FILE: [row(1, '2022-01-01')],
                'latest.json': {ENDPOINT: cursor('2022-01-01')},  # unchanged
                # full, even with --update, as the endpoint is always exported in full:
                'exporting.json': marker(ENDPOINT, 'full', cursor('2022-01-01')),
            },
        ),
        Scenario(
            'update after an interrupted export exports it again',
            initial_files={
                FILE: [row(1, '2023-01-01')],  # only part written before the interruption
                'latest.json': {ENDPOINT: cursor('2022-01-01')},
                'exporting.json': marker(ENDPOINT, 'full', cursor('2022-01-01')),
            },
            args=['--update', ENDPOINT.lower()],
            xero=[Get(ENDPOINT, returns=[row(1, '2023-01-01'), row(2, '2023-02-01')])],
            expected_logging=[
                ('WARNING', f'{ENDPOINT} was interrupted, it will be exported in full')
            ],
            expected_files={
                FILE: [row(1, '2023-01-01'), row(2, '2023-02-01')],
                'latest.json': {ENDPOINT: cursor('2023-02-01')},
                # exporting.json is gone
            },
        ),
    ],
    ids=attrgetter('id'),
)
def test_export(scenario: Scenario, run_scenario: Callable[[Scenario], None]) -> None:
    run_scenario(scenario)

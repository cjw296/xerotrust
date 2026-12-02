from operator import attrgetter
from pathlib import Path
from typing import Any, Callable

import pytest
from click import Abort
from testfixtures import TempDir, compare, replace_on_class

from xerotrust.export import LatestData

from .helpers import Get, Scenario, cannot_undo, check, marker, size, with_note


def journal_entry(number: int, date: str) -> dict[str, Any]:
    return {
        'JournalID': f'journal-{number}',
        'JournalDate': f'{date}T00:00:00+00:00',
        'JournalNumber': number,
    }


def account(number: int, updated: str) -> dict[str, Any]:
    return {'AccountID': f'account-{number}', 'UpdatedDateUTC': f'{updated}T00:00:00+00:00'}


def cursor(number: int, date: str) -> dict[str, Any]:
    return {'JournalDate': f'{date}T00:00:00+00:00', 'JournalNumber': number}


def get_journals(
    offset: int, returns: list[dict[str, Any]] | None = None, raises: BaseException | None = None
) -> Get:
    return Get('Journals', params={'offset': str(offset)}, returns=returns or [], raises=raises)


@pytest.mark.parametrize(
    'scenario',
    [
        Scenario(
            'update appends new journals and moves latest.json on',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            xero=[
                get_journals(
                    offset=1,
                    returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')],
                ),
                get_journals(offset=3),
            ],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),  # appended
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],  # new file
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'update interrupted by Ctrl-C leaves a marker to roll back from',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            xero=[
                get_journals(offset=1, returns=[journal_entry(2, '2023-03-16')]),
                get_journals(offset=2, raises=KeyboardInterrupt()),
            ],
            expected_exception=Abort(),
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),  # written before the interruption
                ],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},  # unchanged
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    # where to cut the file back to:
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'update failing with an error leaves a marker to roll back from',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            xero=[
                get_journals(offset=1, returns=[journal_entry(2, '2023-03-16')]),
                get_journals(offset=2, raises=RuntimeError('Xero is down')),
            ],
            expected_exception=with_note(
                RuntimeError('Xero is down'), "while exporting 'Journals'"
            ),
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),  # written before the failure
                ],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},  # unchanged
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'update after an interrupted update cuts rows back before fetching again',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),  # left by the interrupted update
                ],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[
                get_journals(
                    offset=1,
                    returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[
                ('WARNING', 'Journals was interrupted, its files have been rolled back')
            ],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),  # once, not twice
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
                # exporting.json is gone
            },
        ),
        Scenario(
            'update interrupted after writing all its rows leaves a marker to roll back from',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            xero=[
                get_journals(
                    offset=1,
                    returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')],
                ),
                get_journals(offset=3, raises=KeyboardInterrupt()),
            ],
            expected_exception=Abort(),
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},  # not yet saved
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    # journals-2023-04.jsonl isn't listed, as it didn't exist:
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'update after an interrupted update removes files it created',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[
                get_journals(
                    offset=1,
                    returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[
                ('WARNING', 'Journals was interrupted, its files have been rolled back')
            ],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],  # written once
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'update after an interrupted roll back finishes rolling back',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],  # already cut back
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],  # not yet removed
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[
                get_journals(
                    offset=1,
                    returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[
                ('WARNING', 'Journals was interrupted, its files have been rolled back')
            ],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'full export interrupted leaves a marker to start again from',
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            args=['journals'],
            xero=[
                get_journals(
                    offset=0,
                    returns=[journal_entry(1, '2023-03-15'), journal_entry(2, '2023-03-16')],
                ),
                get_journals(offset=2, raises=KeyboardInterrupt()),
            ],
            expected_exception=Abort(),
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),  # rewritten
                    journal_entry(2, '2023-03-16'),
                ],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},  # unchanged
                'exporting.json': marker('Journals', 'full', cursor(1, '2023-03-15')),  # no lengths
            },
        ),
        Scenario(
            'update after an interrupted full export does a full export',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker('Journals', 'full', cursor(1, '2023-03-15')),
            },
            xero=[
                get_journals(
                    offset=0,  # from the start, not from journal 1
                    returns=[
                        journal_entry(1, '2023-03-15'),
                        journal_entry(2, '2023-03-16'),
                        journal_entry(3, '2023-04-01'),
                    ],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[('WARNING', 'Journals was interrupted, it will be exported in full')],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'update after an interrupted first full export does a full export',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                # no latest.json, as no export had finished
                'exporting.json': marker('Journals', 'full', None),
            },
            xero=[
                get_journals(
                    offset=0,
                    returns=[
                        journal_entry(1, '2023-03-15'),
                        journal_entry(2, '2023-03-16'),
                        journal_entry(3, '2023-04-01'),
                    ],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[('WARNING', 'Journals was interrupted, it will be exported in full')],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'update after an interrupted start over does a full export',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {},  # Journals already dropped before the interruption
                'exporting.json': marker('Journals', 'full', cursor(1, '2023-03-15')),
            },
            xero=[
                get_journals(
                    offset=0,
                    returns=[
                        journal_entry(1, '2023-03-15'),
                        journal_entry(2, '2023-03-16'),
                        journal_entry(3, '2023-04-01'),
                    ],
                ),
                get_journals(offset=3),
            ],
            expected_logging=[('WARNING', 'Journals was interrupted, it will be exported in full')],
            expected_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
            },
        ),
        Scenario(
            'update interrupted after saving latest.json needs a person',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},  # already moved on
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),  # doesn't match latest.json
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[],
            expected_exception=cannot_undo('Journals', 'latest.json has changed since it started'),
            expected_files={  # untouched
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'full export interrupted after saving latest.json needs a person',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},  # already moved on
                'exporting.json': marker('Journals', 'full', cursor(1, '2023-03-15')),
            },
            xero=[],
            expected_exception=cannot_undo('Journals', 'latest.json has changed since it started'),
            expected_files={  # untouched
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(3, '2023-04-01')},
                'exporting.json': marker('Journals', 'full', cursor(1, '2023-03-15')),
            },
        ),
        Scenario(
            'file shorter than when the interrupted update started needs a person',
            args=['--update', 'journals'],
            initial_files={
                'journals-2023-03.jsonl': [],  # shorter than the length recorded below
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[],
            expected_exception=cannot_undo(
                'Journals', 'Tenant 1/journals-2023-03.jsonl is shorter than when it started'
            ),
            expected_files={  # untouched
                'journals-2023-03.jsonl': [],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'file missing since the interrupted update started needs a person',
            args=['--update', 'journals'],
            initial_files={
                # no journals-2023-03.jsonl, though a length is recorded for it below
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
            xero=[],
            expected_exception=cannot_undo(
                'Journals', 'Tenant 1/journals-2023-03.jsonl is shorter than when it started'
            ),
            expected_files={  # untouched
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
                'exporting.json': marker(
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
        Scenario(
            'endpoints finished before an interruption are kept',
            initial_files={
                'accounts.jsonl': [account(1, '2022-01-01')],
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},
            },
            args=['--update', 'accounts', 'journals'],
            xero=[
                Get('Accounts', returns=[account(1, '2023-01-01')]),
                get_journals(offset=1, raises=KeyboardInterrupt()),
            ],
            expected_exception=Abort(),
            expected_files={
                'accounts.jsonl': [account(1, '2023-01-01')],  # kept
                'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                'latest.json': {
                    'Accounts': {'UpdatedDateUTC': '2023-01-01T00:00:00+00:00'},  # kept
                    'Journals': cursor(1, '2023-03-15'),
                },
                'exporting.json': marker(  # only for Journals
                    'Journals',
                    'update',
                    cursor(1, '2023-03-15'),
                    lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
                ),
            },
        ),
    ],
    ids=attrgetter('id'),
)
def test_export(scenario: Scenario, run_scenario: Callable[[Scenario], None]) -> None:
    run_scenario(scenario)


@pytest.mark.parametrize('update', [True, False], ids=['update', 'full'])
def test_rows_written_before_latest_saved(
    update: bool, tenant: TempDir, run_scenario: Callable[[Scenario], None]
) -> None:
    if update:
        args = ['--update', 'journals']
        xero = [
            get_journals(
                offset=1, returns=[journal_entry(2, '2023-03-16'), journal_entry(3, '2023-04-01')]
            ),
            get_journals(offset=3),
        ]
        exporting = marker(
            'Journals',
            'update',
            cursor(1, '2023-03-15'),
            lengths={'journals-2023-03.jsonl': size(journal_entry(1, '2023-03-15'))},
        )
    else:
        args = ['journals']
        xero = [
            get_journals(
                offset=0,
                returns=[
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                    journal_entry(3, '2023-04-01'),
                ],
            ),
            get_journals(offset=3),
        ]
        exporting = marker('Journals', 'full', cursor(1, '2023-03-15'))
    original_save = LatestData.save
    saved = []

    def save(latest: LatestData, path: Path) -> None:
        # Every row latest.json is about to claim must already be in the files:
        check(
            tenant,
            {
                'journals-2023-03.jsonl': [
                    journal_entry(1, '2023-03-15'),
                    journal_entry(2, '2023-03-16'),
                ],
                'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                'latest.json': {'Journals': cursor(1, '2023-03-15')},  # about to be replaced
                'exporting.json': exporting,
            },
        )
        saved.append(path.name)
        original_save(latest, path)

    with replace_on_class(LatestData.save, save):
        run_scenario(
            Scenario(
                'rows written before latest.json is saved',
                initial_files={
                    'journals-2023-03.jsonl': [journal_entry(1, '2023-03-15')],
                    'latest.json': {'Journals': cursor(1, '2023-03-15')},
                },
                xero=xero,
                args=args,
                expected_files={
                    'journals-2023-03.jsonl': [
                        journal_entry(1, '2023-03-15'),
                        journal_entry(2, '2023-03-16'),
                    ],
                    'journals-2023-04.jsonl': [journal_entry(3, '2023-04-01')],
                    'latest.json': {'Journals': cursor(3, '2023-04-01')},
                },
            )
        )

    compare(expected=['latest.json'], actual=saved)

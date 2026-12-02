from operator import attrgetter
from typing import Any, Callable

import pytest
from click import Abort

from .helpers import Get, Scenario, marker, size


def bank_transaction(number: int, date: str, updated: str) -> dict[str, Any]:
    return {
        'BankTransactionID': f'bank-transaction-{number}',
        'Date': f'{date}T00:00:00+00:00',
        'UpdatedDateUTC': f'{updated}T00:00:00+00:00',
    }


def cursor(updated: str) -> dict[str, Any]:
    return {'UpdatedDateUTC': f'{updated}T00:00:00+00:00'}


def get_bank_transactions(
    page: int,
    since: str | None = None,
    returns: list[dict[str, Any]] | None = None,
    raises: BaseException | None = None,
) -> Get:
    return Get(
        'BankTransactions',
        params={'page': str(page), 'pageSize': '1000'},
        headers={'If-Modified-Since': since} if since else None,
        returns=returns or [],
        raises=raises,
    )


@pytest.mark.parametrize(
    'scenario',
    [
        Scenario(
            'update appends changed transactions and moves latest.json on',
            initial_files={
                'transactions-2023-03.jsonl': [bank_transaction(1, '2023-03-15', '2023-03-15')],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},
            },
            args=['--update', 'banktransactions'],
            xero=[
                get_bank_transactions(
                    page=1,
                    since='Wed, 15 Mar 2023 00:00:00 GMT',
                    returns=[
                        bank_transaction(2, '2023-03-16', '2023-03-16'),
                        bank_transaction(3, '2023-04-01', '2023-04-01'),
                    ],
                ),
                get_bank_transactions(page=2, since='Wed, 15 Mar 2023 00:00:00 GMT'),
            ],
            expected_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),  # appended
                ],
                'transactions-2023-04.jsonl': [
                    bank_transaction(3, '2023-04-01', '2023-04-01')  # new file
                ],
                'latest.json': {'BankTransactions': cursor('2023-04-01')},
            },
        ),
        Scenario(
            'update interrupted between pages leaves a marker to roll back from',
            initial_files={
                'transactions-2023-03.jsonl': [bank_transaction(1, '2023-03-15', '2023-03-15')],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},
            },
            args=['--update', 'banktransactions'],
            xero=[
                get_bank_transactions(
                    page=1,
                    since='Wed, 15 Mar 2023 00:00:00 GMT',
                    returns=[bank_transaction(2, '2023-03-16', '2023-03-16')],
                ),
                get_bank_transactions(
                    page=2,
                    since='Wed, 15 Mar 2023 00:00:00 GMT',  # same as page 1
                    raises=KeyboardInterrupt(),
                ),
            ],
            expected_exception=Abort(),
            expected_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),  # written before
                ],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},  # unchanged
                'exporting.json': marker(
                    'BankTransactions',
                    'update',
                    cursor('2023-03-15'),
                    # where to cut the file back to:
                    lengths={
                        'transactions-2023-03.jsonl': size(
                            bank_transaction(1, '2023-03-15', '2023-03-15')
                        )
                    },
                ),
            },
        ),
        Scenario(
            'update after an interrupted update cuts rows back and removes files it created',
            initial_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),  # to be cut back
                ],
                'transactions-2023-04.jsonl': [
                    bank_transaction(3, '2023-04-01', '2023-04-01')  # to be removed
                ],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},
                'exporting.json': marker(
                    'BankTransactions',
                    'update',
                    cursor('2023-03-15'),
                    lengths={
                        'transactions-2023-03.jsonl': size(
                            bank_transaction(1, '2023-03-15', '2023-03-15')
                        )
                    },
                ),
            },
            args=['--update', 'banktransactions'],
            xero=[
                get_bank_transactions(
                    page=1,
                    since='Wed, 15 Mar 2023 00:00:00 GMT',
                    returns=[
                        bank_transaction(2, '2023-03-16', '2023-03-16'),
                        bank_transaction(3, '2023-04-01', '2023-04-01'),
                    ],
                ),
                get_bank_transactions(page=2, since='Wed, 15 Mar 2023 00:00:00 GMT'),
            ],
            expected_logging=[
                ('WARNING', 'BankTransactions was interrupted, its files have been rolled back')
            ],
            expected_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),  # once, not twice
                ],
                'transactions-2023-04.jsonl': [
                    bank_transaction(3, '2023-04-01', '2023-04-01')  # once, not twice
                ],
                'latest.json': {'BankTransactions': cursor('2023-04-01')},
                # exporting.json is gone
            },
        ),
        Scenario(
            'full export interrupted between pages leaves a marker to start again from',
            initial_files={
                'transactions-2023-03.jsonl': [bank_transaction(1, '2023-03-15', '2023-03-15')],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},
            },
            args=['banktransactions'],
            xero=[
                get_bank_transactions(
                    page=1,
                    returns=[
                        bank_transaction(1, '2023-03-15', '2023-03-15'),
                        bank_transaction(2, '2023-03-16', '2023-03-16'),
                    ],
                ),
                get_bank_transactions(page=2, raises=KeyboardInterrupt()),
            ],
            expected_exception=Abort(),
            expected_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),  # rewritten
                    bank_transaction(2, '2023-03-16', '2023-03-16'),
                ],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},  # unchanged
                'exporting.json': marker(
                    'BankTransactions',
                    'full',
                    cursor('2023-03-15'),  # no lengths
                ),
            },
        ),
        Scenario(
            'update after an interrupted full export does a full export',
            initial_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),
                ],
                'latest.json': {'BankTransactions': cursor('2023-03-15')},
                'exporting.json': marker('BankTransactions', 'full', cursor('2023-03-15')),
            },
            args=['--update', 'banktransactions'],
            xero=[
                get_bank_transactions(
                    page=1,  # no If-Modified-Since, so everything
                    returns=[
                        bank_transaction(1, '2023-03-15', '2023-03-15'),
                        bank_transaction(2, '2023-03-16', '2023-03-16'),
                        bank_transaction(3, '2023-04-01', '2023-04-01'),
                    ],
                ),
                get_bank_transactions(page=2),
            ],
            expected_logging=[
                ('WARNING', 'BankTransactions was interrupted, it will be exported in full')
            ],
            expected_files={
                'transactions-2023-03.jsonl': [
                    bank_transaction(1, '2023-03-15', '2023-03-15'),
                    bank_transaction(2, '2023-03-16', '2023-03-16'),
                ],
                'transactions-2023-04.jsonl': [bank_transaction(3, '2023-04-01', '2023-04-01')],
                'latest.json': {'BankTransactions': cursor('2023-04-01')},
            },
        ),
    ],
    ids=attrgetter('id'),
)
def test_export(scenario: Scenario, run_scenario: Callable[[Scenario], None]) -> None:
    run_scenario(scenario)

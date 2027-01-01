import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from click.testing import CliRunner, Result
from pytest_insta import SnapshotFixture
from click import ClickException
from testfixtures import TempDir, compare
from testfixtures.formats import JSON, Format

from xerotrust.authentication import Credentials
from xerotrust.main import cli


class JSONLines:
    """
    A testfixtures format for files with one JSON document per line, such as exports.
    """

    suffixes: Sequence[str] = ('.jsonl',)

    def parse(self, data: str) -> list[Any]:
        return [json.loads(line) for line in data.splitlines()]

    def render(self, obj: list[Any]) -> str:
        return ''.join(json.dumps(item) + '\n' for item in obj)


FORMATS: tuple[Format, ...] = (JSON, JSONLines())


def check(folder: TempDir, expected: dict[str, Any]) -> None:
    """
    Check ``folder`` holds exactly the files in ``expected``, with .json and .jsonl files given as
    parsed values.
    """
    folder.compare(list(expected), files_only=True)
    compare(expected=expected, actual={name: folder.parse(name) for name in expected})


@dataclass
class FileChecker:
    tmp_path: Path

    def __call__(self, expected: dict[str, str | SnapshotFixture]) -> None:
        expected_files = {}
        for relative_path, expected_value in expected.items():
            if isinstance(expected_value, SnapshotFixture):
                expected_content = expected_value(Path(relative_path).with_suffix('.txt').name)
            else:
                expected_content = expected_value
            if isinstance(expected_content, str):
                expected_content = expected_content.rstrip('\n')
            expected_files[relative_path] = expected_content
        actual_files = {}
        for path in self.tmp_path.rglob('*'):
            if path.is_file():
                relative_path = str(path.relative_to(self.tmp_path))
                actual_files[relative_path] = path.read_text().rstrip('\n')
        compare(expected=expected_files, actual=actual_files)


XERO_API_URL = "https://api.xero.com/api.xro/2.0"
XERO_CONNECTIONS_URL = "https://api.xero.com/connections"
XERO_CONTACTS_URL = f"{XERO_API_URL}/Contacts"
XERO_JOURNALS_URL = f"{XERO_API_URL}/Journals"


SAMPLE_CREDENTIALS = Credentials(
    client_id="CLIENT_ID",
    client_secret="FOO",
    token={"access_token": "test_token"},
)


def run_cli(
    auth_path: Path, *args: str, input: str | None = None, expected_return_code: int = 0
) -> Result:
    args_ = ["--auth", str(auth_path)]
    args_.extend(args)
    result = CliRunner().invoke(cli, args_, catch_exceptions=False, input=input)
    compare(result.exit_code, expected=expected_return_code, suffix=result.output)
    return result


def add_tenants_response(pook: Any, tenants: list[dict[str, str]] | None = None) -> None:
    pook.get(
        XERO_CONNECTIONS_URL,
        reply=200,
        # id and tenantID are not the same here, we need to use tenantId
        response_json=tenants or [{"id": "bad", "tenantId": "t1", "tenantName": "Tenant 1"}],
    )


def write_jsonl_file(path: Path, lines: list[dict[str, Any]]) -> None:
    path.write_text('\n'.join(json.dumps(j) for j in lines) + '\n')


TENANT = {'tenantId': 't1', 'tenantName': 'Tenant 1'}


def in_xero_format(row: dict[str, Any]) -> dict[str, Any]:
    """
    Convert the dates in a row as exported into the form Xero's API returns them in.
    """
    return {
        key: f'/Date({int(datetime.fromisoformat(value).timestamp() * 1000)}+0000)/'
        if 'Date' in key
        else value
        for key, value in row.items()
    }


def minute_limit(retry_after: int) -> dict[str, str]:
    """
    The headers Xero documents for a 429 response when the minute limit is reached.
    """
    return {
        'Retry-After': str(retry_after),
        'X-AppMinLimit-Remaining': '9929',
        'X-MinLimit-Remaining': '0',
        'X-DayLimit-Remaining': '4531',
        'X-Rate-Limit-Problem': 'minute',
    }


def daily_limit(retry_after: int) -> dict[str, str]:
    """
    The headers Xero documents for a 429 response when the daily limit is reached.
    """
    return {
        'Retry-After': str(retry_after),
        'X-DayLimit-Remaining': '0',
        'X-Rate-Limit-Problem': 'day',
    }


@dataclass
class Get:
    """
    A request to Xero's API, along with the rows it returns, the headers of the rate limit
    response it gets, or the exception it raises.
    Rows are given as they are exported.
    """

    endpoint: str
    params: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    returns: Sequence[dict[str, Any]] = ()
    raises: BaseException | None = None
    rate_limit: dict[str, str] | None = None

    def mock(self, pook: Any) -> None:
        matching: dict[str, Any] = {}
        if self.params:
            matching['params'] = self.params
        if self.headers:
            matching['headers'] = self.headers
        if self.rate_limit is not None:
            pook.get(
                f'{XERO_API_URL}/{self.endpoint}',
                **matching,
                reply=429,
                response_headers=self.rate_limit,
            )
            return
        mock = pook.get(
            f'{XERO_API_URL}/{self.endpoint}',
            **matching,
            reply=200,
            response_json={
                'Status': 'OK',
                self.endpoint: [in_xero_format(row) for row in self.returns],
            },
        )
        if self.raises is not None:
            mock.error(self.raises)


@dataclass
class Scenario:
    """
    An export run against a tenant's folder, and what it should leave behind.
    """

    id: str
    #: The files in the tenant's folder, with .json and .jsonl files given as parsed values.
    initial_files: dict[str, Any]
    #: The requests the export makes to Xero, in order.
    xero: Sequence[Get]
    #: The arguments to ``xerotrust export``, other than ``--path``.
    args: Sequence[str]
    expected_files: dict[str, Any]
    expected_exception: BaseException | None = None
    #: The ``(level, message)`` of each log entry at WARNING and above.
    expected_logging: Sequence[tuple[str, str]] = ()


def size(*rows: dict[str, Any]) -> int:
    """
    The number of bytes ``rows`` take up in an exported file.
    """
    return len(JSONLines().render(list(rows)))


def marker(
    endpoint: str,
    mode: str,
    start: dict[str, Any] | None,
    lengths: dict[str, int] | None = None,
) -> dict[str, Any]:
    """
    The contents of ``exporting.json`` while ``endpoint`` is being exported.
    """
    entry: dict[str, Any] = {'mode': mode, 'from': start}
    if lengths is not None:
        entry['lengths'] = lengths
    entry['started'] = '2026-12-02T10:15:00+00:00'
    entry['pid'] = 1234
    return {endpoint: entry}


def with_note[E: BaseException](exception: E, note: str) -> E:
    exception.add_note(note)
    return exception


def cannot_undo(endpoint: str, problem: str) -> ClickException:
    return ClickException(
        f'Tenant 1/exporting.json shows an export of {endpoint} was interrupted, but {problem}, '
        'so it cannot be undone automatically. '
        'Check its files and Tenant 1/latest.json, then delete Tenant 1/exporting.json.'
    )

import json
import logging
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from os import getpid, remove, truncate
from pathlib import Path
from time import sleep
from typing import Callable, Any, IO, Self, TypeAlias, Iterable, ClassVar, cast

from xero.exceptions import XeroRateLimitExceeded

from xerotrust.exceptions import InterruptedExportError, RateLimitDeferred
from xerotrust.transform import DateTimeEncoder

Serializer: TypeAlias = Callable[[dict[str, Any]], str]


class Split(StrEnum):
    NONE = 'none'
    YEARS = 'years'
    MONTHS = 'months'
    DAYS = 'days'


SplitSuffix = {
    Split.NONE: '',
    Split.YEARS: '-%Y',
    Split.MONTHS: '-%Y-%m',
    Split.DAYS: '-%Y-%m-%d',
}


class FileManager:
    """
    Manages writing lines to files based on their path.
    Keeps a pool of files open for efficient writing.
    """

    def __init__(self, max_open_files: int = 10, serializer: Serializer = str) -> None:
        self.max_open_files = max_open_files
        self.serializer = serializer
        self._open_files: "OrderedDict[Path, IO[str]]" = OrderedDict()
        self._seen_paths: set[Path] = set()

    def write(self, item: dict[str, Any], path: Path, append: bool = False) -> None:
        if path not in self._open_files:
            logging.info(f'opening {path}')
            if len(self._open_files) >= self.max_open_files:
                oldest_path, oldest_file = self._open_files.popitem(last=False)
                oldest_file.close()
            path.parent.mkdir(parents=True, exist_ok=True)  # Ensure the directory exists
            mode = 'a' if append or path in self._seen_paths else 'w'
            self._open_files[path] = path.open(mode, encoding='utf-8')
        else:
            self._open_files.move_to_end(path)
        self._seen_paths.add(path)
        print(self.serializer(item), file=self._open_files[path])

    def close(self) -> None:
        """Close all open files."""
        for f in self._open_files.values():
            f.close()
        self._open_files.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: Any | None,
    ) -> None:
        self.close()


MARKER = 'exporting.json'


def parse_dates(data: dict[str, Any]) -> dict[str, Any]:
    return {
        key: datetime.fromisoformat(value) if 'Date' in key else value
        for key, value in data.items()
    }


class LatestData(dict[str, dict[str, datetime | int] | None]):
    @classmethod
    def load(cls, path: Path) -> Self:
        instance = cls()
        if path.exists():
            for endpoint, data in json.loads(path.read_text()).items():
                instance[endpoint] = parse_dates(data) if data else data
        return instance

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self, cls=DateTimeEncoder, indent=2))


def mark(
    root: Path,
    endpoint: str,
    start: dict[str, datetime | int] | None,
    appending_to: Iterable[Path] | None,
) -> None:
    """
    Record that ``endpoint`` is about to write its files, so that if the export is interrupted
    before its ``latest.json`` is saved, the next run can tell and undo what was written.

    :param start: the endpoint's entry in ``latest.json`` before this export.
    :param appending_to: for an update, the files that rows may be appended to;
        ``None`` when the endpoint's files are being rewritten.
    """
    entry: dict[str, Any] = {'mode': 'full' if appending_to is None else 'update', 'from': start}
    if appending_to is not None:
        entry['lengths'] = {
            str(path.relative_to(root)): path.stat().st_size for path in sorted(appending_to)
        }
    entry['started'] = datetime.now(UTC)
    entry['pid'] = getpid()
    (root / MARKER).write_text(json.dumps({endpoint: entry}, cls=DateTimeEncoder, indent=2))


def unmark(root: Path) -> None:
    remove(root / MARKER)


def recover(root: Path, exports: Mapping[str, 'Export']) -> None:
    """
    Undo whatever an interrupted export wrote after the ``latest.json`` it left behind.

    An interrupted update has its files cut back to their lengths when it started, and any files
    it created removed. An interrupted full export has its entry in ``latest.json`` removed, so
    that the endpoint is exported in full again.

    :raises InterruptedExportError: if what is on disk doesn't match what was recorded, in
        which case it is left for a person to look at.
    """
    marker = root / MARKER
    if not marker.exists():
        return
    latest_path = root / 'latest.json'
    latest = LatestData.load(latest_path)
    for endpoint, entry in json.loads(marker.read_text()).items():

        def interrupted(problem: str) -> InterruptedExportError:
            return InterruptedExportError(
                f'{marker} shows an export of {endpoint} was interrupted, but {problem}, '
                f'so it cannot be undone automatically. Check its files and {latest_path}, '
                f'then delete {marker}.'
            )

        start = parse_dates(entry['from']) if entry['from'] else entry['from']
        current = latest.get(endpoint)
        if entry['mode'] == 'full':
            if current not in (start, None):
                raise interrupted('latest.json has changed since it started')
            if current is not None:
                del latest[endpoint]
                latest.save(latest_path)
            logging.warning(f'{endpoint} was interrupted, it will be exported in full')
        else:
            if current != start:
                raise interrupted('latest.json has changed since it started')
            lengths: dict[str, int] = entry['lengths']
            for name, length in lengths.items():
                path = root / name
                if not path.exists() or path.stat().st_size < length:
                    raise interrupted(f'{path} is shorter than when it started')
            for path in sorted(root.glob(exports[endpoint].files)):
                name = str(path.relative_to(root))
                if name in lengths:
                    truncate(path, lengths[name])
                else:
                    remove(path)
            logging.warning(f'{endpoint} was interrupted, its files have been rolled back')
    unmark(root)


Namer: TypeAlias = Callable[[dict[str, Any]], str]


DEFAULT_RATE_LIMIT_MAX_WAIT = 120


def retry_on_rate_limit[T, **P](
    manager_method: Callable[P, T], max_wait: int, *args: P.args, **kwargs: P.kwargs
) -> T:
    if max_wait < 0:
        raise ValueError('max_wait must be nonnegative')
    while True:
        try:
            return manager_method(*args, **kwargs)
        except XeroRateLimitExceeded as e:
            headers = e.response.headers
            seconds = int(headers['retry-after'])
            if seconds < 0:
                raise ValueError('Retry-After must be nonnegative')
            if (
                headers.get('X-Rate-Limit-Problem', '').strip().lower() == 'day'
                or headers.get('X-DayLimit-Remaining') == '0'
                or seconds > max_wait
            ):
                raise RateLimitDeferred(
                    f'Rate limit reached. Retry in at least {seconds} seconds. Export incomplete.'
                ) from e
            logging.warning(f'Rate limit exceeded, waiting {seconds} seconds')
            sleep(seconds)


@dataclass
class Export:
    latest_fields: ClassVar[tuple[str, ...]] = 'CreatedDateUTC', 'UpdatedDateUTC'
    supports_update: ClassVar[bool] = False
    #: For exports that support update, a glob matching every file an update may append to.
    files: ClassVar[str] = ''

    file_name: str | None = None
    latest: dict[str, int | datetime] | None = None

    def name(self, item: dict[str, Any], split: Split) -> str:
        assert self.file_name is not None
        return self.file_name

    def _raw_items(
        self, manager: Any, latest: dict[str, int | datetime] | None, *, max_wait: int
    ) -> Iterable[dict[str, Any]]:
        return retry_on_rate_limit(manager.all, max_wait)

    def items(
        self,
        manager: Any,
        latest: dict[str, int | datetime] | None,
        *,
        max_wait: int = DEFAULT_RATE_LIMIT_MAX_WAIT,
    ) -> Iterable[dict[str, Any]]:
        self.latest = dict(latest) if latest else {}
        for item in self._raw_items(manager, latest, max_wait=max_wait):
            for field in self.latest_fields:
                value = item.get(field)
                if value is not None:
                    current = self.latest.get(field)
                    self.latest[field] = value if current is None else max(current, value)
            yield item


@dataclass
class PagedExport(Export):
    """Fetch document pages, including details omitted from unpaged collections."""

    page_size: int = 1000

    def _raw_items(
        self, manager: Any, latest: dict[str, int | datetime] | None, *, max_wait: int
    ) -> Iterable[dict[str, Any]]:
        page = 1
        while entries := retry_on_rate_limit(
            manager.filter, max_wait, page=page, pageSize=self.page_size
        ):
            yield from entries
            page += 1


@dataclass
class StaticExport(Export):
    """Export class for endpoints that don't support incremental updates."""

    latest_fields: ClassVar[tuple[str, ...]] = ()
    supports_update: ClassVar[bool] = False


@dataclass
class JournalsExport(Export):
    latest_fields: ClassVar[tuple[str, ...]] = ('JournalDate', 'JournalNumber')
    supports_update: ClassVar[bool] = True
    files: ClassVar[str] = 'journals*.jsonl'

    def name(self, item: dict[str, Any], split: Split) -> str:
        pattern = f'journals{SplitSuffix[split]}.jsonl'
        return item['JournalDate'].strftime(pattern)  # type: ignore[no-any-return]

    def _raw_items(
        self, manager: Any, latest: dict[str, int | datetime] | None, *, max_wait: int
    ) -> Iterable[dict[str, Any]]:
        offset = 0 if latest is None else latest.get('JournalNumber', 0)
        while entries := retry_on_rate_limit(manager.filter, max_wait, offset=offset):
            yield from entries
            offset = entries[-1]['JournalNumber']


@dataclass
class BankTransactionsExport(Export):
    latest_fields: ClassVar[tuple[str, ...]] = ('UpdatedDateUTC',)
    supports_update: ClassVar[bool] = True
    files: ClassVar[str] = 'transactions*.jsonl'

    page_size: int = 1000

    def name(self, item: dict[str, Any], split: Split) -> str:
        pattern = f'transactions{SplitSuffix[split]}.jsonl'
        return item['Date'].strftime(pattern)  # type: ignore[no-any-return]

    def _raw_items(
        self, manager: Any, latest: dict[str, int | datetime] | None, *, max_wait: int
    ) -> Iterable[dict[str, Any]]:
        page = 1
        while True:
            kwargs: dict[str, Any] = {'page': page, 'pageSize': self.page_size}
            if latest is not None:
                kwargs['since'] = cast(datetime, latest['UpdatedDateUTC'])
            entries = retry_on_rate_limit(manager.filter, max_wait, **kwargs)
            if not entries:
                break
            yield from entries
            page += 1

    def items(
        self,
        manager: Any,
        latest: dict[str, int | datetime] | None,
        *,
        max_wait: int = DEFAULT_RATE_LIMIT_MAX_WAIT,
    ) -> Iterable[dict[str, Any]]:
        # A copy, so every page is requested with the same If-Modified-Since:
        self.latest = dict(latest) if latest is not None else None
        original_latest = cast(datetime, latest['UpdatedDateUTC']) if latest is not None else None
        for item in self._raw_items(manager, latest, max_wait=max_wait):
            if original_latest is not None and item['UpdatedDateUTC'] <= original_latest:
                continue

            if self.latest is None:
                self.latest = {'UpdatedDateUTC': item['UpdatedDateUTC']}
            else:
                updated = item['UpdatedDateUTC']
                self.latest['UpdatedDateUTC'] = max(updated, self.latest['UpdatedDateUTC'])

            yield item


EXPORTS = {
    'Accounts': Export("accounts.jsonl"),
    'Contacts': Export("contacts.jsonl"),
    'Journals': JournalsExport(),
    'BankTransactions': BankTransactionsExport(),
    'BankTransfers': Export("banktransfers.jsonl"),
    'Invoices': PagedExport("invoices.jsonl"),
    'CreditNotes': PagedExport("creditnotes.jsonl"),
    'Currencies': StaticExport("currencies.jsonl"),
    'Items': Export("items.jsonl"),
    'ManualJournals': PagedExport("manualjournals.jsonl"),
    'Organisations': Export("organisations.jsonl"),
    'Overpayments': Export("overpayments.jsonl"),
    'Payments': Export("payments.jsonl"),
    'Prepayments': Export("prepayments.jsonl"),
    'PurchaseOrders': Export("purchaseorders.jsonl"),
    'RepeatingInvoices': StaticExport("repeatinginvoices.jsonl"),
    'TaxRates': StaticExport("taxrates.jsonl"),
    'TrackingCategories': StaticExport("trackingcategories.jsonl"),
    'Users': Export("users.jsonl"),
    'BrandingThemes': Export("brandingthemes.jsonl"),
    'ContactGroups': StaticExport("contactgroups.jsonl"),
    'Quotes': Export("quotes.jsonl"),
    'BatchPayments': Export("batchpayments.jsonl"),
}

import logging
import re
from datetime import UTC, datetime, timedelta
from time import sleep
from typing import Any

import requests

from .authentication import USER_AGENT, Credentials
from .exceptions import RateLimitDeferred, XeroResponseError
from .http import request, retries

API_URL = 'https://api.xero.com'
ACCOUNTING_PATH = 'api.xro/2.0'

ACCOUNTING_ENDPOINTS = (
    'Attachments',
    'Accounts',
    'BankTransactions',
    'BankTransfers',
    'BrandingThemes',
    'BatchPayments',
    'Budgets',
    'ContactGroups',
    'Contacts',
    'CreditNotes',
    'Currencies',
    'Employees',
    'ExpenseClaims',
    'Invoices',
    'Items',
    'Journals',
    'LinkedTransactions',
    'ManualJournals',
    'Organisations',
    'Overpayments',
    'PaymentServices',
    'Payments',
    'Prepayments',
    'PurchaseOrders',
    'Receipts',
    'RepeatingInvoices',
    'Reports',
    'TaxRates',
    'TrackingCategories',
    'Users',
    'Quotes',
)

MS_DATE = re.compile(r'/Date\((-?\d+)(?:([-+]\d\d)(\d\d))?\)/')
ISO_DATE = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d')


def parse_date(text: str) -> Any:
    """
    Parse the date formats used by the Accounting API, returning any other text unchanged.
    """
    if match := MS_DATE.fullmatch(text):
        milliseconds, hours, minutes = (int(group or 0) for group in match.groups())
        # Xero uses a zero timestamp to mean there is no date:
        if milliseconds:
            return datetime.fromtimestamp(0, UTC) + timedelta(
                milliseconds=milliseconds, hours=hours, minutes=minutes
            )
    elif ISO_DATE.fullmatch(text):
        value = datetime.fromisoformat(text)
        # There is nothing to distinguish a date from a datetime that happens to be midnight:
        return value if value.time() != datetime.min.time() else value.date()
    return text


def parse_dates(data: dict[str, Any]) -> dict[str, Any]:
    return {
        key: parse_date(value) if isinstance(value, str) else value for key, value in data.items()
    }


class XeroClient:
    """
    Makes authenticated, read-only requests to any of Xero's APIs.

    Set ``tenant_id`` before requesting anything that belongs to a tenant.

    :param credentials: used to authorize every request.
    :param max_wait: the longest time, in seconds, to wait each time Xero says to slow down,
        or ``None`` to wait for as long as Xero says.
    """

    def __init__(self, credentials: Credentials, max_wait: int | None = None) -> None:
        self.credentials = credentials
        self.max_wait = max_wait
        self.tenant_id: str | None = None

    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        """
        Make a request, waiting and trying again each time Xero says to slow down.

        Network failures and 5xx responses are also tried again, but only a few times.

        :param path: the path below ``https://api.xero.com``, including the API and its version.
        :param params: any query string parameters.
        :param headers: any headers in addition to those needed by every request.
        :raises RateLimitDeferred: if Xero says to wait for longer than ``max_wait``.
        :raises XeroResponseError: if the response is anything other than a success.
        :raises requests.RequestException: if the network is still failing after the last attempt.
        """
        request_headers = {'Accept': 'application/json', 'User-Agent': USER_AGENT}
        if self.tenant_id is not None:
            request_headers['Xero-Tenant-Id'] = self.tenant_id
        request_headers.update(headers or {})
        url = f'{API_URL}/{path}'

        # This is passed as auth because requests replaces an Authorization header given any other
        # way with whatever is in ~/.netrc.
        def authorize(request: requests.PreparedRequest) -> requests.PreparedRequest:
            request.headers['Authorization'] = f'Bearer {token}'
            return request

        while True:
            for attempt in retries(url):
                # Exports can outlast a token, so always get a current one. Refreshing it has its own
                # retries, so don't repeat those here:
                token = self.credentials.access_token()
                with attempt:
                    response = request(
                        'GET', url, params=params, headers=request_headers, auth=authorize
                    )
            if response.status_code == 429:
                seconds = int(response.headers['retry-after'])
                if self.max_wait is not None and seconds > self.max_wait:
                    raise RateLimitDeferred(seconds)
                logging.warning(f'Rate limit exceeded, waiting {seconds} seconds')
                sleep(seconds)
            elif response.status_code == 200:
                return response
            else:
                raise XeroResponseError(response)

    def tenants(self) -> list[dict[str, Any]]:
        """
        Get the tenants that access has been granted to.
        """
        tenants: list[dict[str, Any]] = self.get('connections').json()
        return tenants

    def accounting(self, name: str) -> 'AccountingEndpoint':
        return AccountingEndpoint(self, name)


class AccountingEndpoint:
    """
    An endpoint of the Accounting API, which wraps its rows and has its own date formats.
    """

    def __init__(self, client: XeroClient, name: str) -> None:
        self.client = client
        self.name = name

    def _rows(
        self, path: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> Any:
        response = self.client.get(f'{ACCOUNTING_PATH}/{path}', params, headers)
        try:
            data = response.json(object_hook=parse_dates)
        except requests.JSONDecodeError as e:
            # Such as an HTML error page, even though the response claims to be a success:
            raise XeroResponseError(response) from e
        if data.get('Status') != 'OK':
            raise XeroResponseError(response)
        return data.get(self.name, data)

    def all(self, since: datetime | None = None, **params: int) -> Any:
        """
        Get the endpoint's rows.

        :param since: only return rows modified since this time, which must be in UTC.
        :param params: query string parameters, such as ``page``, ``pageSize`` or ``offset``.
        """
        headers = {}
        if since is not None:
            headers['If-Modified-Since'] = since.strftime('%a, %d %b %Y %H:%M:%S GMT')
        return self._rows(self.name, params, headers)

    def get(self, id_: str) -> Any:
        return self._rows(f'{self.name}/{id_}')

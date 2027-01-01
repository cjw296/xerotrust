import logging
import re
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from time import sleep
from typing import Any

import requests
from xero.auth import OAuth2PKCECredentials

from .exceptions import XeroResponseError

API_URL = 'https://api.xero.com'
ACCOUNTING_PATH = 'api.xro/2.0'
USER_AGENT = f'xerotrust/{version("xerotrust")}'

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
    """

    def __init__(self, credentials: OAuth2PKCECredentials) -> None:
        self.credentials = credentials

    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        """
        Make a request, waiting and trying again for as long as Xero says to slow down.

        :param path: the path below ``https://api.xero.com``, including the API and its version.
        :param params: any query string parameters.
        :param headers: any headers in addition to those needed by every request.
        :raises XeroResponseError: if the response is anything other than a success.
        """
        while True:
            response = requests.get(
                f'{API_URL}/{path}',
                params=params,
                headers={
                    'Accept': 'application/json',
                    'User-Agent': USER_AGENT,
                    'Xero-Tenant-Id': self.credentials.tenant_id,
                    **(headers or {}),
                },
                auth=self.credentials.oauth,
            )
            if response.status_code == 429:
                seconds = int(response.headers['retry-after'])
                logging.warning(f'Rate limit exceeded, waiting {seconds} seconds')
                sleep(seconds)
            elif response.status_code == 200:
                return response
            else:
                raise XeroResponseError(response)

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

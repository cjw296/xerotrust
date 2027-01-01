from collections.abc import Iterator
from typing import Any

import pytest
import requests
from requests.adapters import HTTPAdapter
from testfixtures import compare, replace_on_class

from xerotrust.authentication import TOKEN_URL, Credentials
from xerotrust.client import XeroClient

from .helpers import add_tenants_response

original_send = HTTPAdapter.send


@pytest.fixture()
def timeouts() -> Iterator[list[Any]]:
    # pook doesn't record the timeout, so this is the closest place to the network to see it:
    used = []

    def send(
        self: HTTPAdapter, request: requests.PreparedRequest, **kwargs: Any
    ) -> requests.Response:
        used.append((request.url, kwargs['timeout']))
        return original_send(self, request, **kwargs)

    with replace_on_class(HTTPAdapter.send, send):
        yield used


def expired_credentials() -> Credentials:
    return Credentials('ID', 'SECRET', {'refresh_token': 'old', 'expires_at': 0})


def test_all_requests_have_timeouts(pook: Any, timeouts: list[Any]) -> None:
    pook.post(TOKEN_URL).reply(200).json({'access_token': 'new'})
    add_tenants_response(pook)
    XeroClient(expired_credentials()).tenants()
    compare(
        timeouts,
        expected=[(TOKEN_URL, (10, 60)), ('https://api.xero.com/connections', (10, 60))],
    )

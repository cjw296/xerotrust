from collections.abc import Iterator
from typing import Any
from unittest.mock import Mock, call

import pytest
import requests
from requests.adapters import HTTPAdapter
from testfixtures import LogCapture, ShouldRaise, compare, replace_on_class
from urllib3 import HTTPConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    HTTPError,
    MaxRetryError,
    ProtocolError,
    ReadTimeoutError,
)

from xerotrust.authentication import TOKEN_URL, Credentials, Login
from xerotrust.client import XeroClient
from xerotrust.exceptions import XeroResponseError

from .helpers import (
    SAMPLE_CREDENTIALS,
    TENANT,
    XERO_CONNECTIONS_URL,
    add_tenants_response,
    minute_limit,
)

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


POOL = HTTPConnectionPool('api.xero.com')
DROPPED = ProtocolError('Connection aborted.')


@pytest.mark.parametrize(
    'error, name',
    [
        pytest.param(DROPPED, 'ConnectionError', id='connection dropped'),
        pytest.param(
            MaxRetryError(POOL, '/connections', ConnectTimeoutError()),
            'ConnectTimeout',
            id='connection timed out',
        ),
        pytest.param(
            ReadTimeoutError(POOL, '/connections', 'Read timed out.'),
            'ReadTimeout',
            id='response timed out',
        ),
    ],
)
def test_network_failure_retried(pook: Any, sleeper: Mock, error: HTTPError, name: str) -> None:
    pook.get(XERO_CONNECTIONS_URL).error(error)
    add_tenants_response(pook, [TENANT])
    with LogCapture() as logs:
        compare(XeroClient(SAMPLE_CREDENTIALS).tenants(), expected=[TENANT])
    logs.check(
        ('root', 'WARNING', f'{name} from {XERO_CONNECTIONS_URL}, trying again in 1 seconds')
    )
    compare(sleeper.mock_calls, expected=[call(1)])


def test_response_cut_short_retried(pook: Any, sleeper: Mock) -> None:
    pook.get(
        XERO_CONNECTIONS_URL,
        reply=200,
        response_headers={'Content-Length': '100'},
        response_body='[{"tenantId": ',
    )
    add_tenants_response(pook, [TENANT])
    compare(XeroClient(SAMPLE_CREDENTIALS).tenants(), expected=[TENANT])
    compare(sleeper.mock_calls, expected=[call(1)])


def test_server_error_retried(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=503)
    add_tenants_response(pook, [TENANT])
    with LogCapture() as logs:
        compare(XeroClient(SAMPLE_CREDENTIALS).tenants(), expected=[TENANT])
    logs.check(
        (
            'root',
            'WARNING',
            f'503 Service Unavailable from {XERO_CONNECTIONS_URL}, trying again in 1 seconds',
        )
    )
    compare(sleeper.mock_calls, expected=[call(1)])


def test_network_failures_until_last_attempt(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL).times(5).error(DROPPED)
    with ShouldRaise(requests.ConnectionError, match='Connection aborted.'):
        XeroClient(SAMPLE_CREDENTIALS).tenants()
    compare(sleeper.mock_calls, expected=[call(1), call(2), call(4), call(8)])


def test_server_errors_until_last_attempt(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=502, times=5, response_body='Oops')
    with ShouldRaise(XeroResponseError) as s:
        XeroClient(SAMPLE_CREDENTIALS).tenants()
    compare(str(s.raised), expected=f'502 Bad Gateway from {XERO_CONNECTIONS_URL}: Oops')
    compare(sleeper.mock_calls, expected=[call(1), call(2), call(4), call(8)])


def test_rejected_request_not_retried(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=403)
    with ShouldRaise(XeroResponseError):
        XeroClient(SAMPLE_CREDENTIALS).tenants()
    compare(sleeper.mock_calls, expected=[])


def test_rate_limit_after_failure(pook: Any, sleeper: Mock) -> None:
    pook.get(XERO_CONNECTIONS_URL, reply=500)
    pook.get(XERO_CONNECTIONS_URL, reply=429, response_headers=minute_limit(24))
    pook.get(XERO_CONNECTIONS_URL).error(DROPPED)
    add_tenants_response(pook, [TENANT])
    compare(XeroClient(SAMPLE_CREDENTIALS).tenants(), expected=[TENANT])
    compare(sleeper.mock_calls, expected=[call(1), call(24), call(1)])


def test_refresh_retried_with_same_token(pook: Any, sleeper: Mock) -> None:
    body = 'grant_type=refresh_token&refresh_token=old'
    pook.post(TOKEN_URL).body(body).error(DROPPED)
    pook.post(TOKEN_URL).body(body).reply(503)
    pook.post(TOKEN_URL).body(body).reply(200).json(
        {'access_token': 'new', 'refresh_token': 'new_refresh'}
    )
    credentials = expired_credentials()
    compare(credentials.access_token(), expected='new')
    compare(credentials.token, expected={'access_token': 'new', 'refresh_token': 'new_refresh'})
    compare(sleeper.mock_calls, expected=[call(1), call(2)])


def test_failed_refresh_not_retried_by_client(pook: Any, sleeper: Mock) -> None:
    pook.post(TOKEN_URL).times(5).error(DROPPED)
    with ShouldRaise(requests.ConnectionError, match='Connection aborted.'):
        XeroClient(expired_credentials()).tenants()
    compare(sleeper.mock_calls, expected=[call(1), call(2), call(4), call(8)])


def test_login_not_retried(pook: Any, sleeper: Mock) -> None:
    # An authorization code can only be used once:
    pook.post(TOKEN_URL).error(DROPPED)
    with ShouldRaise(requests.ConnectionError, match='Connection aborted.'):
        Login('ID', redirect_uri='http://localhost:12010/').get_token('code')
    compare(sleeper.mock_calls, expected=[])

import asyncio
import json
import secrets
import time
import webbrowser
from asyncio import Event
from contextvars import ContextVar
from pathlib import Path
from socket import socket
from typing import Iterator, Any
from unittest.mock import MagicMock, Mock, call
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
import requests
from fastapi.testclient import TestClient
from testfixtures import (
    Replace,
    mock_time,
    replace_in_module,
    compare,
    StringComparison,
    Replacer,
    ShouldRaise,
    TempDir,
)
from urllib3.exceptions import ProtocolError

from xerotrust import authentication as authentication_module
from xerotrust.authentication import (
    app,
    AUTHORIZE_URL,
    TOKEN_URL,
    Credentials,
    Login,
    login_context,
    shutdown_event,
    _authenticate,
    authenticate,
    credentials_from_file,
    SCOPES,
)
from xerotrust.client import XeroClient
from xerotrust.exceptions import XeroAPIException, XeroResponseError


@pytest.fixture()
def client() -> TestClient:
    """Provides a TestClient instance for the FastAPI app."""
    return TestClient(app)


@pytest.fixture()
def mock_login() -> Iterator[MagicMock]:
    """
    Provides a mock Login object and manages its context.
    """
    login = MagicMock(spec=Login)
    login.state = "test_state_123"
    mock_context = ContextVar[MagicMock]("login")
    mock_context.set(login)
    with Replace(
        login_context,
        mock_context,
        container=authentication_module,
        name="login_context",
    ):
        yield login


@pytest.fixture(autouse=True)
def mock_shutdown_event() -> Iterator[Event]:
    mock_event = Event()
    with Replace(
        shutdown_event,
        mock_event,
        container=authentication_module,
        name="shutdown_event",
    ):
        yield mock_event


def test_callback_success(
    client: TestClient, mock_login: MagicMock, mock_shutdown_event: Event
) -> None:
    code = "valid_code"

    response = client.get(f"/?code={code}&state={mock_login.state}")

    assert response.status_code == 200
    assert "Authentication Success" in response.text
    mock_login.get_token.assert_called_once_with(code)
    assert mock_shutdown_event.is_set(), "Shutdown event was not set after response"


def test_callback_state_mismatch(
    client: TestClient, mock_login: MagicMock, mock_shutdown_event: Event
) -> None:
    test_code = "valid_code"
    invalid_state = "invalid_state_456"

    response = client.get(f"/?code={test_code}&state={invalid_state}")

    assert response.status_code == 500
    message = (
        "Unexpected state: expected=&#39;test_state_123&#39;, actual=&#39;invalid_state_456&#39;"
    )
    assert message in response.text
    mock_login.get_token.assert_not_called()
    assert mock_shutdown_event.is_set()


def test_callback_error_parameter(
    client: TestClient, mock_login: MagicMock, mock_shutdown_event: Event
) -> None:
    error_message = "access_denied"

    response = client.get(f"/?error={error_message}&state=some_state")

    assert response.status_code == 500
    assert "access_denied" in response.text
    mock_login.get_token.assert_not_called()
    assert mock_shutdown_event.is_set()


@pytest.fixture()
def port() -> int:
    s = socket()
    s.bind(("127.0.0.1", 0))
    _, port = s.getsockname()
    return int(port)


@pytest.mark.asyncio
async def test_async_authenticate_success(
    pook: Any, port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    pook.enable_network("127.0.0.1")
    secret = "EXAMPLE_CLIENT_SECRET"
    mock_open = Mock()
    (
        pook.post(TOKEN_URL)
        .body(
            pook.regex(
                f"grant_type=authorization_code&client_id={secret}"
                f"&redirect_uri=http%3A%2F%2F127.0.0.1%3A{port}%2F"
                f"&code=test_code.+"
            )
        )
        .reply(200)
        .json({"access_token": "mock_token"})
    )
    with (
        replace_in_module(webbrowser.open, mock_open),
        # Make sure we get a stable state token:
        replace_in_module(secrets.token_urlsafe, lambda *args: "mock_token"),
    ):
        task = asyncio.create_task(_authenticate(secret, host="127.0.0.1", port=port))
        await asyncio.sleep(0.1)
        async with httpx.AsyncClient() as client:
            response = await client.get(f"http://127.0.0.1:{port}/?code=test_code&state=mock_token")
        result = await asyncio.wait_for(task, timeout=1)

    mock_open.assert_called_once_with(StringComparison(AUTHORIZE_URL + ".+"))
    compare(response.status_code, expected=200, suffix=response.text)
    compare(
        result,
        expected=Credentials(
            client_id=secret,
            client_secret="PLACEHOLDER",
            token={"access_token": "mock_token"},
        ),
    )

    assert AUTHORIZE_URL in capsys.readouterr().out


@pytest.mark.asyncio
async def test_async_authenticate_failure(
    pook: Any, port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    pook.enable_network("127.0.0.1")
    secret = "EXAMPLE_CLIENT_SECRET"
    mock_open = Mock()
    with (
        replace_in_module(webbrowser.open, mock_open),
        # Make sure we get a stable state token:
        replace_in_module(secrets.token_urlsafe, lambda *args: "mock_token"),
    ):
        task = asyncio.create_task(_authenticate(secret, host="127.0.0.1", port=port))
        await asyncio.sleep(0.1)
        async with httpx.AsyncClient() as client:
            response = await client.get(f"http://127.0.0.1:{port}/?error=unauth&state=mock_token")
        with ShouldRaise(XeroAPIException("Authentication failed, see browser window")):
            await asyncio.wait_for(task, timeout=1)

    compare(response.status_code, expected=500, suffix=response.text)


def test_callback_without_code(client: TestClient, mock_login: MagicMock) -> None:
    response = client.get(f"/?state={mock_login.state}")
    compare(response.status_code, expected=500)
    assert "No authorization code received" in response.text
    mock_login.get_token.assert_not_called()


def test_login_url() -> None:
    # The verifier and challenge are the example in RFC 7636, appendix B:
    login = Login(
        "ID",
        redirect_uri="http://localhost:12010/",
        state="STATE",
        verifier="dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
    )
    url = urlsplit(login.url())
    compare(f"{url.scheme}://{url.netloc}{url.path}", expected=AUTHORIZE_URL)
    compare(
        dict(parse_qsl(url.query)),
        expected={
            "response_type": "code",
            "client_id": "ID",
            "redirect_uri": "http://localhost:12010/",
            "scope": " ".join(SCOPES),
            "state": "STATE",
            "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            "code_challenge_method": "S256",
        },
    )


def test_login_token_request_rejected(pook: Any) -> None:
    pook.post(TOKEN_URL).reply(400).body('{"error": "invalid_grant"}')
    login = Login("ID", redirect_uri="http://localhost:12010/")
    with ShouldRaise(XeroResponseError) as s:
        login.get_token("code")
    compare(
        str(s.raised), expected=f'400 Bad Request from {TOKEN_URL}: {{"error": "invalid_grant"}}'
    )
    compare(login.token, expected=None)


def test_authenticate() -> None:
    credentials = Credentials(client_id="", client_secret="", token={})
    mock = Mock()
    mock._authenticate.return_value = credentials
    mock.asyncio_run.side_effect = lambda x: x
    with Replacer() as replace:
        replace.in_module(_authenticate, mock._authenticate)
        replace.in_module(asyncio.run, mock.asyncio_run, module=asyncio)
        assert authenticate("secret") is credentials
    compare(
        mock.mock_calls,
        expected=[
            call._authenticate("secret", "localhost", 12010),
            call.asyncio_run(credentials),
        ],
    )


class TestCredentialsFromFile:
    @staticmethod
    def make_auth_data(expires_at: float = 0) -> dict[str, Any]:
        return {
            'client_id': 'test_client_id',
            'client_secret': 'test_client_secret',
            'token': {
                'access_token': 'current_access_token',
                'refresh_token': 'current_refresh_token',
                # Not expired by default, credentials.refresh() was 30s lifetime:
                'expires_at': expires_at or (time.time() + 40),
                'scope': SCOPES,
            },
        }

    def test_load_valid_credentials(self, tmp_path: Path) -> None:
        auth_data = self.make_auth_data()
        auth_path = tmp_path / "auth.json"
        auth_path.write_text(json.dumps(auth_data))

        credentials = credentials_from_file(auth_path)

        compare(credentials.client_id, expected=auth_data['client_id'])
        compare(credentials.client_secret, expected=auth_data['client_secret'])
        compare(credentials.token, expected=auth_data['token'])

    def test_load_expired_credentials_refresh_success(self, tmp_path: Path, pook: Any) -> None:
        auth_data = self.make_auth_data(expires_at=time.time() - 1)
        auth_path = tmp_path / "auth.json"
        auth_path.write_text(json.dumps(auth_data))

        new_token_data = {
            'access_token': 'new_access_token',
            'refresh_token': 'new_refresh_token',
            # if expires_in were in here, expires_at would be calculated from it when missing:
            'expires_at': 1234.5678,
            'scope': SCOPES,
        }
        # Mock the refresh token endpoint
        (
            pook.post(TOKEN_URL)
            .body(pook.regex(f"grant_type=refresh_token.+"))
            .reply(200)
            .json(new_token_data)
        )

        credentials = credentials_from_file(auth_path)

        # Check credentials object
        compare(credentials.client_id, expected=auth_data['client_id'])
        compare(credentials.client_secret, expected=auth_data['client_secret'])
        compare(credentials.token, expected=new_token_data)

        # Check updated file content
        compare(
            json.loads(auth_path.read_text()),
            expected={
                'client_id': 'test_client_id',
                'client_secret': 'test_client_secret',
                # make sure the new token data is here so we have both the new access token
                # and the new refresh token saved:
                'token': new_token_data,
            },
        )

    def test_load_expired_credentials_refresh_failure(self, tmp_path: Path, pook: Any) -> None:
        auth_data = self.make_auth_data(expires_at=time.time() - 1)
        auth_path = tmp_path / "auth.json"
        original_file_content = json.dumps(auth_data)
        auth_path.write_text(original_file_content)

        # Mock the refresh token endpoint to return an invalid_grant error
        (pook.post(TOKEN_URL).reply(400).json({"error": "invalid_grant"}))

        with ShouldRaise(XeroResponseError) as s:
            credentials_from_file(auth_path)

        compare(s.raised.__notes__, expected=['You will need to run `xerotrust login` now!'])
        # Ensure the file was not modified:
        compare(auth_path.read_text(), expected=original_file_content)

    @pytest.mark.usefixtures('sleeper')
    @pytest.mark.parametrize(
        'response, expected',
        [
            pytest.param(
                {'error': ProtocolError('Dropped')}, requests.ConnectionError, id='network'
            ),
            pytest.param({'reply': 503}, XeroResponseError, id='server error'),
            pytest.param(
                {'reply': 400, 'response_json': {'error': 'invalid_client'}},
                XeroResponseError,
                id='client rejected',
            ),
        ],
    )
    def test_login_not_suggested_when_it_would_not_help(
        self, pook: Any, temp_dir: TempDir, response: dict[str, Any], expected: type[Exception]
    ) -> None:
        pook.post(TOKEN_URL, times=5, **response)
        path = temp_dir.dump('auth.json', self.make_auth_data(expires_at=time.time() - 1))
        with ShouldRaise(expected, match='') as s:
            credentials_from_file(Path(path))
        compare(getattr(s.raised, '__notes__', []), expected=[])


NOW = 1_800_000_000  # 2027-01-15 08:00 UTC


class TestTokenRefresh:
    @pytest.fixture(autouse=True)
    def now(self) -> Iterator[None]:
        with replace_in_module(time.time, mock_time(2027, 1, 15, 8, delta=0)):
            yield

    @staticmethod
    def make_credentials(tmp_path: Path, expires_in: int, **token: Any) -> Credentials:
        credentials = Credentials(
            'ID',
            'SECRET',
            {
                'access_token': 'old',
                'refresh_token': 'old_refresh',
                'expires_at': NOW + expires_in,
                **token,
            },
            tmp_path / 'auth.json',
        )
        credentials.save(tmp_path / 'auth.json')
        return credentials

    def test_still_valid(self, tmp_path: Path) -> None:
        compare(self.make_credentials(tmp_path, expires_in=30).access_token(), expected='old')

    @pytest.mark.parametrize(
        'scope', ['offline_access files.read', ['offline_access', 'files.read']]
    )
    def test_during_requests(self, tmp_path: Path, pook: Any, scope: str | list[str]) -> None:
        credentials = self.make_credentials(tmp_path, expires_in=29, scope=scope)
        # The scopes granted are requested, rather than everything in SCOPES:
        (
            pook.post(TOKEN_URL)
            .header('Authorization', 'Basic SUQ6U0VDUkVU')
            .body(
                'grant_type=refresh_token&refresh_token=old_refresh&scope=offline_access+files.read'
            )
            .reply(200)
            .json({'access_token': 'new', 'expires_in': 1800})
        )
        for _ in range(2):
            pook.get(
                'https://api.xero.com/connections',
                headers={'Authorization': 'Bearer new'},
                reply=200,
                response_json=[],
            )

        client = XeroClient(credentials)
        client.tenants()
        client.tenants()

        expected = {
            'access_token': 'new',
            'expires_in': 1800,
            'expires_at': NOW + 1800,
            'refresh_token': 'old_refresh',
            'scope': scope,
        }
        compare(credentials.token, expected=expected)
        compare(
            json.loads((tmp_path / 'auth.json').read_text()),
            expected={'client_id': 'ID', 'client_secret': 'SECRET', 'token': expected},
        )

    def test_already_refreshed_by_another_process(self, tmp_path: Path) -> None:
        credentials = self.make_credentials(tmp_path, expires_in=0)
        self.make_credentials(tmp_path, expires_in=1800, access_token='theirs')
        compare(credentials.access_token(), expected='theirs')

    def test_no_file_or_scope(self, pook: Any) -> None:
        (
            pook.post(TOKEN_URL)
            .body('grant_type=refresh_token&refresh_token=old_refresh')
            .reply(200)
            .json({'access_token': 'new', 'refresh_token': 'new_refresh'})
        )
        credentials = Credentials('ID', 'SECRET', {'refresh_token': 'old_refresh', 'expires_at': 0})
        compare(credentials.access_token(), expected='new')
        compare(credentials.token, expected={'access_token': 'new', 'refresh_token': 'new_refresh'})

    def test_no_refresh_token(self) -> None:
        credentials = Credentials('ID', 'SECRET', {'access_token': 'old', 'expires_at': 0})
        with ShouldRaise(
            XeroAPIException('Token cannot be refreshed, run `xerotrust login` again.')
        ):
            credentials.access_token()

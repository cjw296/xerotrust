import asyncio
import base64
import hashlib
import importlib.resources
import json
import secrets
import time
import webbrowser
from contextvars import ContextVar
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any, Awaitable, Callable
from typing import cast
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Response
from fastapi.templating import Jinja2Templates
from hypercorn.asyncio import serve
from hypercorn.config import Config

from .exceptions import XeroAPIException, XeroResponseError
from .http import request, retries

AUTHORIZE_URL = 'https://login.xero.com/identity/connect/authorize'
TOKEN_URL = 'https://identity.xero.com/connect/token'
USER_AGENT = f'xerotrust/{version("xerotrust")}'

# PKCE doesn't use a client secret, but it's in existing authentication files and sent on refresh:
CLIENT_SECRET = 'PLACEHOLDER'

# Refresh tokens this many seconds before they expire, to allow for slow requests and clocks:
EXPIRY_MARGIN = 30

SCOPES = [
    'offline_access',
    'accounting.invoices.read',
    'accounting.payments.read',
    'accounting.banktransactions.read',
    'accounting.manualjournals.read',
    'accounting.contacts.read',
    'accounting.journals.read',
    'accounting.settings.read',
    'files.read',
    # Aged reports are left out, as they need a contactId and explore has no way to provide one:
    'accounting.reports.balancesheet.read',
    'accounting.reports.banksummary.read',
    'accounting.reports.budgetsummary.read',
    'accounting.reports.executivesummary.read',
    'accounting.reports.profitandloss.read',
    'accounting.reports.taxreports.read',
    'accounting.reports.trialbalance.read',
    'accounting.attachments.read',
    'assets.read',
]


def request_token(auth: tuple[str, str] | None = None, **data: str) -> dict[str, Any]:
    response = request(
        'POST',
        TOKEN_URL,
        data=data,
        auth=auth,
        headers={'Accept': 'application/json', 'User-Agent': USER_AGENT},
    )
    if response.status_code != 200:
        raise XeroResponseError(response)
    token: dict[str, Any] = response.json()
    return token


@dataclass
class Credentials:
    """
    A token for Xero's APIs, along with what's needed to refresh it.

    :param path: the file to keep up to date when the token is refreshed.
    """

    client_id: str
    client_secret: str
    token: dict[str, Any]
    path: Path | None = None

    def expired(self) -> bool:
        expires_at: float | None = self.token.get('expires_at')
        return expires_at is not None and expires_at - time.time() < EXPIRY_MARGIN

    def access_token(self) -> str:
        """
        Get an access token that can be used now, refreshing it if necessary.
        """
        if self.expired() and self.path is not None:
            # Refresh tokens can only be used once, so use any that another process has obtained:
            self.token = json.loads(self.path.read_text())['token']
        if self.expired():
            self.refresh()
        return cast(str, self.token['access_token'])

    def refresh(self) -> None:
        if 'refresh_token' not in self.token:
            raise XeroAPIException('Token cannot be refreshed, run `xerotrust login` again.')
        data = {'grant_type': 'refresh_token', 'refresh_token': self.token['refresh_token']}
        # Only what was granted at login can be asked for, which may not be the current SCOPES:
        scope = self.token.get('scope')
        if scope:
            data['scope'] = scope if isinstance(scope, str) else ' '.join(scope)
        try:
            # Xero lets a refresh token be used again for 30 minutes, in case the response was lost:
            # https://developer.xero.com/documentation/guides/oauth2/token-types/
            for attempt in retries(TOKEN_URL):
                with attempt:
                    token = request_token(auth=(self.client_id, self.client_secret), **data)
        except XeroResponseError as e:
            # The OAuth 2.0 error for a refresh token that has expired, been revoked or been used:
            if 'invalid_grant' in e.response.text:
                e.add_note("You will need to run `xerotrust login` now!")
            raise
        if 'expires_in' in token:
            token.setdefault('expires_at', time.time() + token['expires_in'])
        for key in 'refresh_token', 'scope':
            if key in self.token:
                token.setdefault(key, self.token[key])
        self.token = token
        if self.path is not None:
            self.save(self.path)

    def save(self, path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    'client_id': self.client_id,
                    'client_secret': self.client_secret,
                    'token': self.token,
                }
            )
        )


@dataclass
class Login:
    """
    A single attempt at logging in using OAuth 2.0 with PKCE.
    """

    client_id: str
    redirect_uri: str
    state: str = field(default_factory=lambda: secrets.token_urlsafe())
    # Xero requires between 43 and 128 characters:
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64))
    token: dict[str, Any] | None = None

    def url(self) -> str:
        digest = hashlib.sha256(self.verifier.encode('ascii')).digest()
        params = {
            'response_type': 'code',
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'scope': ' '.join(SCOPES),
            'state': self.state,
            'code_challenge': base64.urlsafe_b64encode(digest).decode('ascii').rstrip('='),
            'code_challenge_method': 'S256',
        }
        return f'{AUTHORIZE_URL}?{urlencode(params)}'

    def get_token(self, code: str) -> None:
        self.token = request_token(
            grant_type='authorization_code',
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code=code,
            code_verifier=self.verifier,
        )


app = FastAPI()

# Set up templates and static:
pkg_resources = importlib.resources.files("xerotrust")
templates_dir = cast(Path, pkg_resources / "templates")
templates = Jinja2Templates(directory=templates_dir)

# A global event to signal when to shut down
shutdown_event = asyncio.Event()

# A context var for the current login
login_context = ContextVar[Login]("login")


@app.middleware("http")
async def shutdown_after_response(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Middleware to shut down after serving one response"""
    response = await call_next(request)
    shutdown_event.set()
    return response


@app.exception_handler(XeroAPIException)
async def value_errors(request: Request, exception: XeroAPIException) -> Response:
    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={"error": str(exception)},
        status_code=500,
    )


@app.get("/")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    if error:
        raise XeroAPIException(error)

    login = login_context.get()

    if state != login.state:
        raise XeroAPIException(f"Unexpected state: expected={login.state!r}, actual={state!r}")
    if code is None:
        raise XeroAPIException("No authorization code received")
    login.get_token(code)

    return templates.TemplateResponse(request=request, name="success.html")


async def _authenticate(client_id: str, host: str, port: int) -> Credentials:
    login = Login(client_id, redirect_uri=f"http://{host}:{port}/")
    login_context.set(login)
    url = login.url()
    print("If your web browser doesn't open, please visit: \n", url)
    webbrowser.open(url)

    config = Config()
    config.bind = [f"{host}:{port}"]
    # The type hint for serve's first argument expects a lower-level ASGI callable,
    # but FastAPI instances are valid ASGI applications.
    await serve(app, config, shutdown_trigger=shutdown_event.wait)  # type: ignore[arg-type]

    if not login.token:
        raise XeroAPIException("Authentication failed, see browser window")
    return Credentials(client_id, CLIENT_SECRET, login.token)


def authenticate(client_id: str, host: str = "localhost", port: int = 12010) -> Credentials:
    return asyncio.run(_authenticate(client_id, host, port))


def credentials_from_file(path: Path) -> Credentials:
    data = json.loads(path.read_text())
    credentials = Credentials(data['client_id'], data['client_secret'], data['token'], path)
    if credentials.expired():
        credentials.refresh()
    return credentials

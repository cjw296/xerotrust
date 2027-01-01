import logging
from time import sleep
from typing import Any

import requests
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .exceptions import XeroResponseError

# Seconds to wait for a connection, and then for Xero to send anything:
TIMEOUT = (10, 60)

NETWORK_FAILURES = (
    requests.ConnectionError,
    requests.Timeout,
    # The connection was lost part way through the response:
    requests.exceptions.ChunkedEncodingError,
)


def request(method: str, url: str, **kwargs: Any) -> requests.Response:
    """
    Make a request that fails rather than waiting forever if a connection stalls.

    :param kwargs: anything else accepted by :func:`requests.request`.
    :raises XeroResponseError: if there is a 5xx response. Any other is returned.
    """
    response = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    if response.status_code >= 500:
        raise XeroResponseError(response)
    return response


def may_be_temporary(exception: BaseException) -> bool:
    if isinstance(exception, XeroResponseError):
        return exception.response.status_code >= 500
    return isinstance(exception, NETWORK_FAILURES)


def retries(url: str) -> Retrying:
    """
    Attempts at a request, with increasing waits after network failures and 5xx responses.
    Only use this when it's safe to repeat the request.

    :param url: where the request is sent, for use in log messages.
    """

    def log(state: RetryCallState) -> None:
        assert state.outcome is not None
        exception = state.outcome.exception()
        if isinstance(exception, XeroResponseError):
            problem = f'{exception.response.status_code} {exception.response.reason}'
        else:
            problem = type(exception).__name__
        logging.warning(f'{problem} from {url}, trying again in {state.upcoming_sleep:g} seconds')

    return Retrying(
        retry=retry_if_exception(may_be_temporary),
        stop=stop_after_attempt(5),
        wait=wait_exponential(),
        before_sleep=log,
        sleep=sleep,
        reraise=True,
    )

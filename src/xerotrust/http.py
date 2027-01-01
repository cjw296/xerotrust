from typing import Any

import requests

# Seconds to wait for a connection, and then for Xero to send anything:
TIMEOUT = (10, 60)


def request(method: str, url: str, **kwargs: Any) -> requests.Response:
    """
    Make a request that fails rather than waiting forever if a connection stalls.

    :param kwargs: anything else accepted by :func:`requests.request`.
    """
    return requests.request(method, url, timeout=TIMEOUT, **kwargs)

from click import ClickException
from requests import Response


class XeroAPIException(ValueError):
    """
    An error occurred when interacting with the Xero API
    """


class XeroResponseError(XeroAPIException):
    """
    Xero returned something other than a successful response.
    """

    def __init__(self, response: Response) -> None:
        super().__init__(
            f'{response.status_code} {response.reason} from {response.url}: {response.text}'
        )
        self.response = response


class InterruptedExportError(RuntimeError):
    """
    A previous export was interrupted in a way that can't be undone automatically.
    """


class RateLimitDeferred(ClickException):
    """
    Xero asked for a longer wait than is allowed, so the request must be made again later.
    """

    #: `EX_TEMPFAIL`__, so schedulers can tell this from a failure that needs attention.
    #:
    #: __ https://man.freebsd.org/cgi/man.cgi?query=sysexits&sektion=3
    exit_code = 75

    def __init__(self, seconds: int) -> None:
        super().__init__(f'Rate limit exceeded, try again in {seconds} seconds')
        self.seconds = seconds

    def format_message(self) -> str:
        # Notes say what was being done at the time, such as which endpoint was being exported:
        return '\n'.join([self.message, *getattr(self, '__notes__', ())])

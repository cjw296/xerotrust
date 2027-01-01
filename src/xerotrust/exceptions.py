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

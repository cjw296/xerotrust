class XeroAPIException(ValueError):
    """
    An error occurred when interacting with the Xero API
    """


class InterruptedExportError(RuntimeError):
    """
    A previous export was interrupted in a way that can't be undone automatically.
    """

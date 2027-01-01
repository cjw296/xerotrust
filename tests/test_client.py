from datetime import UTC, date, datetime
from typing import Any

import pytest
from testfixtures import Replacer, ShouldRaise, TempDir, compare

from xerotrust.client import XeroClient, parse_date
from xerotrust.exceptions import XeroResponseError

from .helpers import SAMPLE_CREDENTIALS, XERO_CONNECTIONS_URL, XERO_CONTACTS_URL


@pytest.mark.parametrize(
    'text, expected',
    [
        ('/Date(1678886400123+0000)/', datetime(2023, 3, 15, 13, 20, 0, 123000, tzinfo=UTC)),
        ('/Date(1678886400000)/', datetime(2023, 3, 15, 13, 20, tzinfo=UTC)),
        ('/Date(1678886400000+1300)/', datetime(2023, 3, 16, 2, 20, tzinfo=UTC)),
        ('/Date(-86400000+0000)/', datetime(1969, 12, 31, tzinfo=UTC)),
        # Xero's way of saying there is no date:
        ('/Date(0+0000)/', '/Date(0+0000)/'),
        ('2023-03-15T00:00:00', date(2023, 3, 15)),
        ('2023-03-15T13:20:00', datetime(2023, 3, 15, 13, 20)),
        ('2023-03-15', '2023-03-15'),
        ('Due 2023-03-15T13:20:00', 'Due 2023-03-15T13:20:00'),
    ],
)
def test_parse_date(text: str, expected: Any) -> None:
    compare(parse_date(text), expected=expected, strict=True)


class TestXeroClient:
    def test_error_response(self, pook: Any) -> None:
        pook.get(XERO_CONTACTS_URL, reply=404, response_body='No such endpoint')
        with ShouldRaise(XeroResponseError) as s:
            XeroClient(SAMPLE_CREDENTIALS).accounting('Contacts').all()
        compare(str(s.raised), expected=f'404 Not Found from {XERO_CONTACTS_URL}: No such endpoint')
        compare(s.raised.response.status_code, expected=404)

    @pytest.mark.parametrize('body', ['{"Status": "ERROR"}', '{}', '<html>Maintenance</html>'])
    def test_successful_response_with_bad_body(self, pook: Any, body: str) -> None:
        pook.get(XERO_CONTACTS_URL, reply=200, response_body=body)
        with ShouldRaise(XeroResponseError) as s:
            XeroClient(SAMPLE_CREDENTIALS).accounting('Contacts').all()
        compare(str(s.raised), expected=f'200 OK from {XERO_CONTACTS_URL}: {body}')

    def test_netrc_not_used(self, pook: Any, temp_dir: TempDir) -> None:
        netrc = temp_dir.write('netrc', 'default login someone password secret')
        pook.get(
            XERO_CONNECTIONS_URL,
            headers={'Authorization': 'Bearer test_token'},
            reply=200,
            response_json=[],
        )
        with Replacer() as replace:
            replace.in_environ('NETRC', str(netrc))
            compare(XeroClient(SAMPLE_CREDENTIALS).tenants(), expected=[])

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest
from testfixtures import compare

from xerotrust import assets
from xerotrust.assets import export_assets
from xerotrust.authentication import SCOPES
from xerotrust.read_api import APIError, ReadAPI

from .helpers import add_tenants_response, run_cli

BASE = 'https://api.xero.com/assets.xro/1.0/'


def collection(status: str, page: int = 1, pages: int = 1, total: int = 1) -> dict[str, Any]:
    return {
        'pagination': {'page': page, 'pageCount': pages, 'itemCount': total},
        'items': [{'assetId': f'{status}-{page}', 'assetStatus': status.title()}],
    }


@pytest.fixture()
def auth(tmp_path: Path) -> Path:
    path = tmp_path / 'auth.json'
    path.write_text(
        json.dumps(
            {
                'client_id': 'CLIENT_ID',
                'client_secret': 'FOO',
                'token': {
                    'access_token': 'test_token',
                    'expires_at': time.time() + 3600,
                    'scope': SCOPES,
                },
            }
        )
    )
    return path


@pytest.fixture()
def api(auth: Path) -> ReadAPI:
    return ReadAPI(auth, 't1', 'assets')


def add_page(pook: Any, status: str, page: int, data: Any, tenant: str = 't1') -> None:
    pook.get(
        BASE + 'Assets',
        params={'status': status, 'page': str(page), 'pageSize': '200'},
        headers={'Xero-tenant-id': tenant, 'Authorization': 'Bearer test_token'},
        reply=200,
        response_json=data,
    )


def add_collections(pook: Any, tenant: str = 't1') -> list[dict[str, Any]]:
    pages = [
        ('DRAFT', 1, collection('DRAFT', 1, 2, 2)),
        ('DRAFT', 2, collection('DRAFT', 2, 2, 2)),
        ('REGISTERED', 1, collection('REGISTERED')),
        ('DISPOSED', 1, collection('DISPOSED')),
    ]
    for status, page, data in pages:
        add_page(pook, status, page, data, tenant)
    return [
        dict(row, description='Synthetic detail', originalInvoiceId='invoice-1', metaData={})
        for _, _, data in pages
        for row in data['items']
    ]


def add_details(pook: Any, details: list[dict[str, Any]], tenant: str = 't1') -> None:
    for detail in details:
        pook.get(
            BASE + f"Assets/{detail['assetId']}",
            headers={'Xero-tenant-id': tenant},
            reply=200,
            response_json=detail,
        )


def add_responses(pook: Any, tenant: str = 't1') -> list[dict[str, Any]]:
    details = add_collections(pook, tenant)
    add_details(pook, details, tenant)
    pook.get(
        BASE + 'AssetTypes',
        headers={'Xero-tenant-id': tenant},
        reply=200,
        response_json=[{'assetTypeId': 'type-1'}],
    )
    pook.get(
        BASE + 'Settings',
        headers={'Xero-tenant-id': tenant},
        reply=200,
        response_json={'assetNumberPrefix': 'FA-'},
    )
    return details


def test_assets_all_statuses_and_pages(tmp_path: Path, api: ReadAPI, pook: Any) -> None:
    details = add_responses(pook)
    destination = tmp_path / 'export'
    manifest = export_assets(api, destination)
    compare(manifest['status_counts'], expected={'DRAFT': 2, 'REGISTERED': 1, 'DISPOSED': 1})
    compare(manifest['asset_types'], expected=1)
    compare(manifest['asset_details'], expected=4)
    compare(json.loads((destination / 'assets.json').read_text()), expected=details)
    compare(
        json.loads((destination / 'types.json').read_text()), expected=[{'assetTypeId': 'type-1'}]
    )
    compare(
        json.loads((destination / 'settings.json').read_text()),
        expected={'assetNumberPrefix': 'FA-'},
    )
    compare(
        manifest['files'],
        expected={
            name: hashlib.sha256((destination / name).read_bytes()).hexdigest()
            for name in ('assets.json', 'types.json', 'settings.json')
        },
    )
    compare(json.loads((destination / 'manifest.json').read_text()), expected=manifest)
    assert pook.isdone()


def test_empty_register_is_explicit(tmp_path: Path, api: ReadAPI, pook: Any) -> None:
    for status in assets.STATUSES:
        add_page(
            pook,
            status,
            1,
            {'pagination': {'page': 1, 'pageCount': 0, 'itemCount': 0}, 'items': []},
        )
    pook.get(BASE + 'AssetTypes', reply=200, response_json=[])
    pook.get(BASE + 'Settings', reply=200, response_json={})
    manifest = export_assets(api, tmp_path)
    compare(manifest['status_counts'], expected=dict.fromkeys(assets.STATUSES, 0))
    compare(json.loads((tmp_path / 'assets.json').read_text()), expected=[])
    assert pook.isdone()


@pytest.mark.parametrize(
    'pagination,items,message',
    [
        ({'page': 2, 'pageCount': 2, 'itemCount': 2}, [], 'pagination changed or was malformed'),
        ({'page': 1, 'pageCount': 2, 'itemCount': 2}, {}, 'pagination changed or was malformed'),
        ({'page': 1, 'pageCount': 2, 'itemCount': 2}, [], 'ended before its advertised last page'),
        ({'page': 1, 'pageCount': 1, 'itemCount': 1}, [], 'count does not match'),
        (
            {'page': 1, 'pageCount': 1, 'itemCount': 1},
            [{'assetId': 'a', 'assetStatus': 'Disposed'}],
            'status does not match',
        ),
    ],
)
def test_invalid_first_page(
    tmp_path: Path, api: ReadAPI, pook: Any, pagination: dict[str, int], items: Any, message: str
) -> None:
    add_page(pook, 'DRAFT', 1, {'pagination': pagination, 'items': items})
    (tmp_path / 'manifest.json').write_text('{"complete":true}')
    with pytest.raises(ValueError, match=message):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


@pytest.mark.parametrize(
    'second,message',
    [
        (collection('DRAFT', 2, 2, 3), 'pagination changed or was malformed'),
        (
            {
                'pagination': {'page': 2, 'pageCount': 2, 'itemCount': 2},
                'items': collection('DRAFT')['items'],
            },
            'Duplicate asset ID',
        ),
    ],
)
def test_invalid_later_page(
    tmp_path: Path, api: ReadAPI, pook: Any, second: dict[str, Any], message: str
) -> None:
    add_page(pook, 'DRAFT', 1, collection('DRAFT', 1, 2, 2))
    add_page(pook, 'DRAFT', 2, second)
    with pytest.raises(ValueError, match=message):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


@pytest.mark.parametrize(
    'detail', [[], {'assetId': 'wrong'}, {'assetId': 'DRAFT-1', 'assetStatus': 'Disposed'}]
)
def test_invalid_detail(tmp_path: Path, api: ReadAPI, pook: Any, detail: Any) -> None:
    add_collections(pook)
    pook.get(BASE + 'Assets/DRAFT-1', reply=200, response_json=detail)
    with pytest.raises(ValueError, match='Asset detail does not match'):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


@pytest.mark.parametrize('types,settings', [({}, {}), ([None], {}), ([], [])])
def test_invalid_types_or_settings(
    tmp_path: Path, api: ReadAPI, pook: Any, types: Any, settings: Any
) -> None:
    add_details(pook, add_collections(pook))
    pook.get(BASE + 'AssetTypes', reply=200, response_json=types)
    pook.get(BASE + 'Settings', reply=200, response_json=settings)
    with pytest.raises(ValueError, match='Malformed asset types or settings'):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


def test_collection_http_failure(tmp_path: Path, api: ReadAPI, pook: Any) -> None:
    add_page(pook, 'DRAFT', 1, collection('DRAFT', 1, 2, 2))
    pook.get(BASE + 'Assets', params={'status': 'DRAFT', 'page': '2', 'pageSize': '200'}, reply=403)
    with pytest.raises(APIError, match='HTTP 403'):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


def test_detail_http_failure(tmp_path: Path, api: ReadAPI, pook: Any) -> None:
    add_collections(pook)
    pook.get(BASE + 'Assets/DRAFT-1', reply=403)
    with pytest.raises(APIError, match='HTTP 403'):
        export_assets(api, tmp_path)
    assert not (tmp_path / 'manifest.json').exists()


def test_command_without_prior_export(tmp_path: Path, auth: Path, pook: Any) -> None:
    add_tenants_response(pook)
    details = add_responses(pook)
    root = tmp_path / 'new-export'
    result = run_cli(auth, 'export-assets', '--path', str(root))
    compare(result.output, expected='Fixed assets: 4 assets, 1 types\n')
    compare(
        json.loads((root / 'Tenant 1/tenant.json').read_text()),
        expected={'id': 'bad', 'tenantId': 't1', 'tenantName': 'Tenant 1'},
    )
    compare(json.loads((root / 'Tenant 1/fixed-assets/assets.json').read_text()), expected=details)
    assert pook.isdone()


def test_command_tenant_selection(tmp_path: Path, auth: Path, pook: Any) -> None:
    add_tenants_response(
        pook, [{'tenantId': 't1', 'tenantName': 'One'}, {'tenantId': 't2', 'tenantName': 'Two'}]
    )
    add_responses(pook, 't2')
    root = tmp_path / 'export'
    run_cli(auth, 'export-assets', '--tenant', 't2', '--path', str(root))
    compare(sorted(p.name for p in root.iterdir()), expected=['Two'])
    assert pook.isdone()


def test_unknown_tenant(tmp_path: Path, auth: Path, pook: Any) -> None:
    add_tenants_response(pook)
    result = run_cli(
        auth,
        'export-assets',
        '--tenant',
        'unknown',
        '--path',
        str(tmp_path),
        expected_return_code=1,
    )
    compare(result.output, expected='Error: Unknown connected tenant: unknown\n')


@pytest.mark.parametrize('name', ['../outside', '/absolute', '.'])
def test_unsafe_tenant_name(tmp_path: Path, auth: Path, pook: Any, name: str) -> None:
    add_tenants_response(pook, [{'tenantId': 't1', 'tenantName': name}])
    with pytest.raises(ValueError, match='Tenant directory must stay within'):
        run_cli(auth, 'export-assets', '--path', str(tmp_path))


def test_symlink_tenant(tmp_path: Path, auth: Path, pook: Any) -> None:
    root = tmp_path / 'export'
    root.mkdir()
    (root / 'Tenant 1').symlink_to(tmp_path, target_is_directory=True)
    add_tenants_response(pook)
    with pytest.raises(ValueError, match='Tenant directory must stay within'):
        run_cli(auth, 'export-assets', '--path', str(root))


@pytest.mark.parametrize('update', [False, True])
def test_normal_export_fixed_assets(tmp_path: Path, auth: Path, pook: Any, update: bool) -> None:
    add_tenants_response(pook)
    details = add_responses(pook)
    root = tmp_path / 'export'
    root.mkdir()
    args = ['--update'] if update else []
    run_cli(auth, 'export', 'fixedassets', '--tenant', 't1', '--path', str(root), *args)
    compare(json.loads((root / 'Tenant 1/fixed-assets/assets.json').read_text()), expected=details)
    compare(json.loads((root / 'Tenant 1/latest.json').read_text()), expected={})
    assert pook.isdone()


def test_permission_failure_does_not_report_success(tmp_path: Path, auth: Path, pook: Any) -> None:
    add_tenants_response(pook)
    pook.get(BASE + 'Assets', params={'status': 'DRAFT', 'page': '1', 'pageSize': '200'}, reply=403)
    with pytest.raises(APIError, match='HTTP 403'):
        run_cli(auth, 'export', 'fixedassets', '--path', str(tmp_path))
    assert not (tmp_path / 'Tenant 1/latest.json').exists()
    assert not (tmp_path / 'Tenant 1/fixed-assets/manifest.json').exists()

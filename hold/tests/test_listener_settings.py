import sys
from unittest.mock import Mock

import pytest

from corio import Path, debug
from hold.api import DnsApi
from hold.settings import Settings
from hold.transformer import KeyDNS


@pytest.mark.asyncio
@pytest.mark.parametrize(('dns_host', 'api_settings'), [
    (None, {}),
    ('192.0.2.17', {}),
    (None, {'host': '192.0.2.19'}),
    (None, {'port': 8123}),
])
async def test_listeners_from_yaml(tmp_path, monkeypatch, dns_host, api_settings):
    server = {
        'port': 5353,
        'client': {'host': 'upstream.invalid', 'url': 'https://upstream.invalid/query'},
        'rewriter': {'items': [], 'blocklist': {'url': 'https://list.invalid/'}},
    }
    config = {'server': server, 'cache': str(tmp_path / 'cache')}
    if dns_host:
        server['host'] = dns_host
    if api_settings:
        config['api'] = api_settings
    path = Path(tmp_path / 'listeners.yaml')
    path.write_data(config)
    monkeypatch.setattr(sys, 'argv', ['hold', '--config', str(path)])

    listeners = []

    async def capture_start(api):
        listeners.append((api.dns_server.host, api.dns_server.port, api.config.host, api.config.port))

    monkeypatch.setattr(DnsApi, 'start', capture_start)
    await Settings().run()
    assert listeners == [(
        dns_host or '127.0.0.1', 5353,
        api_settings.get('host', '127.0.0.1'), api_settings.get('port', DnsApi.PORT),
    )]


@pytest.mark.asyncio
async def test_cli_port_override_preserves_other_settings_and_wires_blocklist_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = Path(tmp_path / 'settings.yaml')
    cache_path = tmp_path / 'dns-cache'
    path.write_data({
        'cache': str(cache_path),
        'api': {'host': '192.0.2.15', 'port': 8123},
        'server': {
            'host': '192.0.2.10',
            'port': 53,
            'client': {'host': 'upstream.invalid', 'url': 'https://upstream.invalid/query'},
            'rewriter': {
                'items': [],
                'blocklist': {'url': 'https://list.invalid/policy', 'limit': 19},
            },
        },
    })
    monkeypatch.setattr(sys, 'argv', ['hold', '--config', str(path), '--server', '{"port":5353}'])
    monkeypatch.setattr(debug, 'trace', Mock())
    settings = Settings()

    launch = Mock()

    async def start(api: DnsApi) -> None:
        launch()
        assert (api.host, api.port) == ('192.0.2.15', 8123)
        assert (api.dns_server.host, api.dns_server.port) == ('192.0.2.10', 5353)
        blocklist = api.dns_server.rewriter.blocklist
        assert blocklist.url == 'https://list.invalid/policy'
        assert blocklist.limit == 19
        assert blocklist.disk is settings.disk
        assert blocklist.disk.path == cache_path
        unmatched = KeyDNS(name='unmatched.test.', records='AAAA')
        assert api.dns_server.rewriter.get(unmatched) is unmatched
        raise KeyboardInterrupt

    monkeypatch.setattr(DnsApi, 'start', start)
    with settings.disk:
        await settings.run()
    launch.assert_called_once_with()

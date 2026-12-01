import sys

import pytest
import yaml

from hold.api import DnsApi
from hold.settings import Settings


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
    path = tmp_path / 'listeners.yaml'
    path.write_text(yaml.safe_dump(config))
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

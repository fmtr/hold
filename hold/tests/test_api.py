import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock

import httpx
import pytest
from dns import message, rcode, rrset

from corio import Path
from corio.caching import Disk
from corio.dns.dm import Exchange, Response
from hold.api import DnsApi, RefreshBlocklist, ToggleBlocking
from hold.blocklist import BlockList
from hold.proxy import AdBlockDoHProxy
from hold.settings import APISettings
from hold.transformer import TransformerDNS


@pytest.mark.asyncio
async def test_refresh_blocklist_runs_off_event_loop_and_fetches_once():
    event_loop_thread = threading.get_ident()
    cache = {'cached': 'stale'}

    def refresh_blocklist(*, clear: bool) -> int:
        assert threading.get_ident() != event_loop_thread
        assert cache == {'cached': 'stale'}
        return 17

    refresh = Mock(side_effect=refresh_blocklist)
    server = SimpleNamespace(rewriter=SimpleNamespace(refresh_blocklist=refresh), cache=cache)
    endpoint = RefreshBlocklist(SimpleNamespace(dns_server=server))

    assert await endpoint.run() == 17
    refresh.assert_called_once_with(clear=True)
    assert not cache


@pytest.mark.asyncio
async def test_toggle_blocking_clears_cached_responses():
    class Cache(dict):
        def clear(self):
            super().clear()

    cache = Cache(blocked_query="NXDOMAIN")
    server = SimpleNamespace(cache=cache, is_block_enabled=True)
    endpoint = ToggleBlocking(SimpleNamespace(dns_server=server))

    assert await endpoint.run() is False
    assert not cache


@pytest.mark.asyncio
async def test_startup_blocklist_load_waits_until_dns_is_serving():
    dns_started = False
    refreshed_after_start = False

    class Rewriter:
        def refresh_blocklist(self):
            nonlocal refreshed_after_start
            refreshed_after_start = dns_started
            return 17

    class Server:
        rewriter = Rewriter()

        async def wait_started(self):
            nonlocal dns_started
            dns_started = True

    api = SimpleNamespace(dns_server=Server())
    assert await DnsApi.load_blocklist(api) == 17
    assert refreshed_after_start


@pytest.mark.asyncio
async def test_control_routes_are_post_only_and_invalidate_live_cache() -> None:
    cache = {'cached': 'NXDOMAIN', 'cached_other': 'NOERROR'}
    server = SimpleNamespace(
        cache=cache, is_block_enabled=True, rewriter=Mock(),
    )
    server.rewriter.refresh_blocklist.return_value = 4
    api = DnsApi(SimpleNamespace(api=APISettings(), server=server))
    paths = ('/cache/clear', '/blocking/toggle', '/blocking/refresh')
    transport = httpx.ASGITransport(app=api.app)

    async with httpx.AsyncClient(transport=transport, base_url='http://api.test') as client:
        for path in paths:
            reply = await client.get(path)
            assert reply.status_code == 405
        assert len(cache) == 2
        assert server.is_block_enabled is True
        server.rewriter.refresh_blocklist.assert_not_called()

        for expected in (2, 0):
            reply = await client.post('/cache/clear')
            assert reply.status_code == 200
            assert reply.json() == expected
            assert not cache

        for expected in (False, True):
            cache['cached'] = 'stale'
            reply = await client.post('/blocking/toggle')
            assert reply.status_code == 200
            assert reply.json() is expected
            assert server.is_block_enabled is expected
            assert not cache

        cache['cached'] = 'stale'
        reply = await client.post('/blocking/refresh')
        assert reply.status_code == 200
        assert reply.json() == 4
        assert not cache
        server.rewriter.refresh_blocklist.assert_called_once_with(clear=True)


@pytest.mark.asyncio
async def test_start_runs_http_dns_and_blocklist_with_dns_readiness_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http_entered = asyncio.Event()
    dns_ready = asyncio.Event()

    async def serve() -> None:
        http_entered.set()
        await dns_ready.wait()

    async def start_dns() -> None:
        await http_entered.wait()
        dns_ready.set()

    def refresh_blocklist() -> int:
        assert dns_ready.is_set()
        return 3

    server = SimpleNamespace(
        start=AsyncMock(side_effect=start_dns),
        wait_started=AsyncMock(side_effect=dns_ready.wait),
        rewriter=SimpleNamespace(refresh_blocklist=Mock(side_effect=refresh_blocklist)),
    )
    api = DnsApi(SimpleNamespace(api=APISettings(), server=server))
    http = SimpleNamespace(serve=AsyncMock(side_effect=serve))
    monkeypatch.setattr(DnsApi, 'server', PropertyMock(return_value=http))

    await asyncio.wait_for(api.start(), timeout=5)

    http.serve.assert_awaited_once_with()
    server.start.assert_awaited_once_with()
    server.wait_started.assert_awaited_once_with()
    server.rewriter.refresh_blocklist.assert_called_once_with()


@pytest.mark.asyncio
async def test_api_refresh_invalidates_cached_blocks_and_cached_allows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = 'https://list.invalid/policy'
    request = httpx.Request('GET', url)
    download = Mock(side_effect=[
        httpx.Response(200, request=request, text='old.test CNAME .'),
        httpx.Response(200, request=request, text='new.test CNAME .'),
    ])
    monkeypatch.setattr(BlockList, 'CLIENT', SimpleNamespace(get=download))
    blocklist = BlockList(url=url)
    rewriter = TransformerDNS(items=[], blocklist=blocklist, is_recursive=True)

    async def resolve(pending: Exchange) -> None:
        reply = pending.request.get_response_template()
        reply.answer.append(rrset.from_text(pending.request.name, 40, 'IN', 'A', '192.0.2.13'))
        pending.response = Response.from_message(reply)

    upstream = AsyncMock(side_effect=resolve)
    proxy = AdBlockDoHProxy(port=5353, rewriter=rewriter, client=SimpleNamespace(resolve=upstream))
    api = DnsApi(SimpleNamespace(api=APISettings(), server=proxy))
    transport = httpx.ASGITransport(app=api.app)

    async def resolve_code(name: str) -> rcode.Rcode:
        query = message.make_query(name, 'A')
        exchange = Exchange.from_wire(query.to_wire(), ip='192.0.2.100', port=5353, is_internal=True)
        await proxy.handle(exchange)
        return exchange.response.rcode

    with Disk(tmp_path) as disk:
        blocklist.disk = disk
        assert rewriter.refresh_blocklist() == 1
        assert await resolve_code('old.test.') == rcode.NXDOMAIN
        assert await resolve_code('new.test.') == rcode.NOERROR
        assert len(proxy.cache) == 2

        async with httpx.AsyncClient(transport=transport, base_url='http://api.test') as client:
            reply = await client.post('/blocking/refresh')

        assert reply.status_code == 200
        assert reply.json() == 1
        assert not proxy.cache
        assert await resolve_code('old.test.') == rcode.NOERROR
        assert await resolve_code('new.test.') == rcode.NXDOMAIN

    assert download.call_count == 2
    assert upstream.await_count == 2

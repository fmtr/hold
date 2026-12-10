from unittest.mock import AsyncMock, Mock, sentinel

import pytest
from dns import message, rrset

from corio.dns.dm import Exchange
from hold.client import Upstreams
from hold.transformer import KeyDNS, RuleUpstream


@pytest.mark.asyncio
@pytest.mark.parametrize(('name', 'record_type', 'expected'), [
    ('print.private.test.', 'A', 0),
    ('print.private.test.', 'AAAA', 1),
    ('print.private.test.', 'TXT', 2),
    ('private.test.', 'A', 2),
    ('print.private.test.example.', 'A', 2),
])
async def test_routes_current_name_and_original_record_type(
    name: str, record_type: str, expected: int,
) -> None:
    clients = [Mock(resolve=AsyncMock(return_value=sentinel.result)) for _ in range(3)]
    source = r'{SUBDOMAIN}\.private\.test\.'
    upstreams = Upstreams(items=[
        RuleUpstream(source=KeyDNS(name=source, records='A'), target=clients[0]),
        RuleUpstream(source=KeyDNS(name=source, records='AAAA'), target=clients[1]),
    ], default=clients[2])
    query = message.make_query('alias.public.test.', record_type)
    exchange = Exchange.from_wire(query.to_wire(), ip='192.0.2.100', port=5353)
    exchange.answers_pre.append(rrset.from_text(query.question[0].name, 30, 'IN', 'CNAME', name))

    assert await upstreams.resolve(exchange) is sentinel.result
    assert clients[expected].resolve.await_count == 1
    assert clients[expected].resolve.await_args.args[0] is exchange
    for index, client in enumerate(clients):
        if index != expected:
            client.resolve.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('routed_count', [0, 2])
async def test_close_awaits_every_configured_resolver(routed_count: int) -> None:
    default = Mock(aclose=AsyncMock())
    routes = [
        RuleUpstream(
            source=KeyDNS(name=fr'resolver{index}\.test\.', records='AAAA'),
            target=Mock(aclose=AsyncMock()),
        )
        for index in range(routed_count)
    ]
    upstreams = Upstreams(items=routes, default=default)

    await upstreams.aclose()

    default.aclose.assert_awaited_once_with()
    for route in routes:
        route.target.aclose.assert_awaited_once_with()

from types import SimpleNamespace
from unittest.mock import AsyncMock

import dns
import pytest

from corio.dns.dm import Exchange, Response
from hold.blocklist import BlockList
from hold.caching import CacheDNS
from hold.constants import BLACKHOLE
from hold.proxy import AdBlockDoHProxy
from hold.transformer import KeyDNS, RuleDNS, TransformerDNS


def make_exchange(name="hello.test.", record_type="A"):
    query = dns.message.make_query(name, record_type)
    return Exchange.from_wire(query.to_wire(), ip="127.0.0.1", port=5353)


@pytest.mark.asyncio
async def test_address_rewrite_is_final_and_skips_upstream():
    class Rewriter:
        def get(self, key):
            return KeyDNS(name="1.2.3.4", records="A")

    class Upstream:
        called = False

        async def resolve(self, exchange):
            self.called = True

    upstream = Upstream()
    proxy = AdBlockDoHProxy(
        host="127.0.0.1",
        port=5353,
        rewriter=Rewriter(),
        client=upstream,
    )
    exchange = make_exchange()

    await proxy.resolve(exchange)

    assert exchange.is_complete
    assert not upstream.called
    assert exchange.response.rcode == dns.rcode.NOERROR
    assert exchange.response.answer.to_text().endswith("A 1.2.3.4")


@pytest.mark.asyncio
async def test_cname_rewrite_continues_upstream():
    class Rewriter:
        def get(self, key):
            if key.name == "hello.test.":
                return KeyDNS(name="target.lan.", records="CNAME")
            return key

    class Upstream:
        called = False

        async def resolve(self, exchange):
            self.called = True
            response = exchange.request.get_response_template()
            response.answer.append(
                dns.rrset.from_text("target.lan.", 60, "IN", "A", "1.2.3.4")
            )
            exchange.response = exchange.response.from_message(response)

    upstream = Upstream()
    proxy = AdBlockDoHProxy(
        host="127.0.0.1",
        port=5353,
        rewriter=Rewriter(),
        client=upstream,
    )
    exchange = make_exchange()

    await proxy.resolve(exchange)

    assert upstream.called
    assert exchange.is_complete
    assert [answer.rdtype for answer in exchange.response.message.answer] == [
        dns.rdatatype.CNAME,
        dns.rdatatype.A,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('blocking', [True, False])
@pytest.mark.parametrize('source', ['downloaded', 'explicit-rule'])
async def test_question_blackhole_respects_live_blocking_switch(blocking: bool, source: str) -> None:
    blocklist = BlockList(url='unused')
    rules = []
    if source == 'downloaded':
        blocklist.domains = frozenset({'denied.test.'})
    else:
        rules.append(RuleDNS(KeyDNS(r'cdn\.DeNied\.test\.', 'AAAA'), BLACKHOLE))
    rewriter = TransformerDNS(items=rules, blocklist=blocklist, is_recursive=True)
    exchange = make_exchange('cdn.DeNied.test.', 'AAAA')
    answer = dns.rrset.from_text('cdn.DeNied.test.', 31, 'IN', 'AAAA', '2001:db8::10')

    async def resolve(pending: Exchange) -> None:
        reply = dns.message.make_response(pending.query_last)
        reply.answer.append(answer)
        pending.response = Response.from_message(reply)

    upstream = AsyncMock(side_effect=resolve)
    proxy = AdBlockDoHProxy(
        port=5353, rewriter=rewriter, client=SimpleNamespace(resolve=upstream), is_block_enabled=blocking,
    )

    assert await proxy.resolve(exchange) is exchange
    assert exchange.is_complete
    reply = dns.message.from_wire(exchange.response.message.to_wire())
    assert reply.question == exchange.request.message.question
    assert reply.id == exchange.request.message.id
    if blocking:
        upstream.assert_not_called()
        assert reply.rcode() == dns.rcode.NXDOMAIN
        assert reply.answer == []
        assert exchange.response.blocked_by == 'cdn.DeNied.test.'
        return

    upstream.assert_awaited_once_with(exchange)
    assert reply.rcode() == dns.rcode.NOERROR
    assert reply.answer == [answer]
    assert exchange.response.blocked_by is None


@pytest.mark.asyncio
@pytest.mark.parametrize('blocking', [True, False])
async def test_upstream_checks_middle_answer_after_local_cname(blocking: bool) -> None:
    blocklist = BlockList(url='unused')
    blocklist.domains = frozenset({'denied.test.'})
    rewriter = TransformerDNS(
        blocklist=blocklist,
        is_recursive=True,
        items=[
            RuleDNS(KeyDNS(r'entry\.test\.', 'A'), KeyDNS('front.test.', 'CNAME')),
            RuleDNS(KeyDNS(r'middle\.test\.', 'CNAME'), KeyDNS('denied.test.', 'CNAME')),
        ],
    )
    exchange = make_exchange('entry.test.')
    chain = [
        dns.rrset.from_text('front.test.', 123, 'IN', 'CNAME', 'middle.test.'),
        dns.rrset.from_text('middle.test.', 77, 'IN', 'CNAME', 'origin.test.'),
        dns.rrset.from_text('origin.test.', 12, 'IN', 'A', '192.0.2.10'),
    ]

    async def resolve(pending: Exchange) -> None:
        assert pending.query_last.question == dns.message.make_query('front.test.', 'A').question
        reply = dns.message.make_response(pending.query_last)
        reply.answer.extend(chain)
        pending.response = Response.from_message(reply)

    upstream = AsyncMock(side_effect=resolve)
    proxy = AdBlockDoHProxy(
        port=5353, rewriter=rewriter, client=SimpleNamespace(resolve=upstream), is_block_enabled=blocking,
    )

    await proxy.resolve(exchange)

    upstream.assert_awaited_once_with(exchange)
    assert exchange.is_complete
    reply = dns.message.from_wire(exchange.response.message.to_wire())
    assert reply.question == exchange.request.message.question
    if blocking:
        assert reply.rcode() == dns.rcode.NXDOMAIN
        assert reply.answer == []
        assert exchange.response.blocked_by == 'middle.test.'
        return

    assert reply.rcode() == dns.rcode.NOERROR
    assert exchange.response.blocked_by is None
    first, *remaining = reply.answer
    assert first.name == exchange.request.name
    assert first.rdtype == dns.rdatatype.CNAME
    assert first[0].target.to_text() == 'front.test.'
    assert remaining == chain
    assert [answer.ttl for answer in remaining] == [123, 77, 12]


@pytest.mark.asyncio
async def test_response_cache_is_shared_by_queries_but_not_proxy_instances() -> None:
    rewriter = TransformerDNS(items=[], blocklist=BlockList(url='unused'))

    async def resolve(pending: Exchange) -> None:
        reply = pending.request.get_response_template()
        reply.answer.append(dns.rrset.from_text(pending.request.name, 60, 'IN', 'A', '192.0.2.12'))
        pending.response = Response.from_message(reply)

    upstream = AsyncMock(side_effect=resolve)
    client = SimpleNamespace(resolve=upstream)
    first_proxy = AdBlockDoHProxy(port=5353, rewriter=rewriter, client=client)
    second_proxy = AdBlockDoHProxy(port=5354, rewriter=rewriter, client=client)
    assert isinstance(first_proxy.cache, CacheDNS)

    for proxy, query_id, expected_calls in [(first_proxy, 1, 1), (first_proxy, 2, 1), (second_proxy, 3, 2)]:
        query = dns.message.make_query('cached.test.', 'A', id=query_id)
        exchange = Exchange.from_wire(query.to_wire(), ip='192.0.2.100', port=5353, is_internal=True)

        await proxy.handle(exchange)

        assert upstream.await_count == expected_calls
        assert exchange.is_complete
        assert exchange.response.message.id == query_id
        assert [record.address for record in exchange.response.answer] == ['192.0.2.12']


@pytest.mark.asyncio
async def test_upstream_exception_does_not_cache_servfail_or_leak_partial_answers() -> None:
    rewriter = TransformerDNS(
        blocklist=BlockList(url='unused'),
        is_recursive=True,
        items=[RuleDNS(KeyDNS(r'alias\.test\.', 'A'), KeyDNS('origin.test.', 'CNAME'))],
    )
    transient_error = TimeoutError('synthetic upstream timeout')
    upstream_answer = dns.rrset.from_text('origin.test.', 60, 'IN', 'A', '192.0.2.12')
    upstream = AsyncMock()

    async def resolve(pending: Exchange) -> None:
        reply = dns.message.make_response(pending.query_last)
        reply.answer.append(upstream_answer)
        pending.response = Response.from_message(reply)
        if upstream.await_count == 1:
            raise transient_error

    upstream.side_effect = resolve
    proxy = AdBlockDoHProxy(port=5353, rewriter=rewriter, client=SimpleNamespace(resolve=upstream))
    failed = make_exchange('alias.test.')
    failed.is_internal = True

    await proxy.handle(failed)

    assert failed.is_complete
    assert failed.response.rcode == dns.rcode.SERVFAIL
    assert failed.response.message.answer == []
    assert failed.response.message.question == failed.request.message.question
    assert failed.key not in proxy.cache

    recovered = make_exchange('alias.test.')
    recovered.is_internal = True
    await proxy.handle(recovered)

    assert upstream.await_count == 2
    assert recovered.response.rcode == dns.rcode.NOERROR
    local, remote = recovered.response.message.answer
    assert local[0].target.to_text() == 'origin.test.'
    assert remote == upstream_answer
    assert proxy.cache[recovered.key] is recovered.response

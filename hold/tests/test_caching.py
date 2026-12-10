from datetime import datetime, timedelta

import pytest
from dns import message, rcode, rrset

from corio.dns.dm import Response
from hold.caching import CacheDNS


@pytest.mark.parametrize('short_ttl', [0, 1, 7])
def test_cache_expires_at_shortest_answer_ttl(short_ttl: int) -> None:
    now = datetime(2025, 1, 1)
    cache = CacheDNS(timer=lambda: now)
    reply = message.make_response(message.make_query('alias.test.', 'A'))
    reply.answer.extend([
        rrset.from_text('alias.test.', 80, 'IN', 'CNAME', 'origin.test.'),
        rrset.from_text('origin.test.', short_ttl, 'IN', 'A', '192.0.2.10'),
        rrset.from_text('origin.test.', 120, 'IN', 'TXT', 'metadata'),
    ])
    response = Response.from_message(reply)
    cache['alias'] = response

    if short_ttl:
        now += timedelta(seconds=short_ttl, microseconds=-1)
        assert cache['alias'] is response
        now += timedelta(microseconds=1)

    assert 'alias' not in cache
    with pytest.raises(KeyError):
        cache['alias']


def test_negative_cache_honors_response_ttl_override() -> None:
    now = datetime(2025, 1, 1)
    cache = CacheDNS(timer=lambda: now)
    reply = message.make_response(message.make_query('missing.test.', 'A'))
    reply.set_rcode(rcode.NXDOMAIN)
    response = Response.from_message(reply, ttl_defaults={'NXDOMAIN': 13})
    cache['missing'] = response

    now += timedelta(seconds=12)
    assert cache['missing'] is response
    now += timedelta(seconds=1)
    assert 'missing' not in cache

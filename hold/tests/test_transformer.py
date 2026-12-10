import pytest
from dns import message, rdataclass, rdatatype

from corio.patterns import RewriteCircularLoopError
from hold.blocklist import BlockList
from hold.constants import ANSWER_PRE_TTL, BLACKHOLE
from hold.transformer import KeyDNS, RuleDNS, TransformerDNS


@pytest.mark.parametrize(('name', 'records', 'expected'), [
    ('api.service.test.', 'AAAA', 'api.lan.test.'),
    ('API-2.service.test.', 'CNAME', 'API-2.lan.test.'),
    ('api.service.test.', 'TXT', None),
    ('nested.api.service.test.', 'A', None),
    ('apiXservice.test.', 'A', None),
    ('api.service.test.extra.', 'A', None),
    ('api.service.test', 'A', None),
])
def test_rule_captures_whole_label_and_matches_entire_key(
    name: str, records: str, expected: str | None,
) -> None:
    source = KeyDNS(name=r'{SUBDOMAIN}\.service\.test\.', records='A|AAAA|CNAME')
    transformer = TransformerDNS(
        is_recursive=True,
        blocklist=BlockList(url='unused'),
        items=[
            RuleDNS(source=source, target=KeyDNS(name='{SUBDOMAIN}.lan.test.', records='CNAME')),
            RuleDNS(source=source, target=BLACKHOLE),
        ],
    )
    key = KeyDNS(name=name, records=records)

    result = transformer.get(key)

    if expected is None:
        assert result is key
        return

    assert result == KeyDNS(name=expected, records='CNAME')
    assert key == KeyDNS(name=name, records=records)


def test_recursive_rule_uses_changed_record_type_and_dotted_capture() -> None:
    transformer = TransformerDNS(
        is_recursive=True,
        blocklist=BlockList(url='unused'),
        items=[
            RuleDNS(
                source=KeyDNS(name=r'{SUBDOMAINS}\.public\.test\.', records='AAAA'),
                target=KeyDNS(name='{SUBDOMAINS}.private.test.', records='CNAME'),
            ),
            RuleDNS(
                source=KeyDNS(name=r'one\.two\.private\.test\.', records='CNAME'),
                target=KeyDNS(name='2001:db8::12', records='AAAA'),
            ),
        ],
    )

    result = transformer.get(KeyDNS(name='one.two.public.test.', records='AAAA'))

    assert result == KeyDNS(name='2001:db8::12', records='AAAA')
    answer = result.to_rrset('one.two.public.test.')
    query = message.make_query('one.two.public.test.', 'AAAA')
    assert answer.name == query.question[0].name
    assert answer.rdclass == rdataclass.IN
    assert answer.rdtype == rdatatype.AAAA
    assert answer.ttl == ANSWER_PRE_TTL
    assert [record.address for record in answer] == ['2001:db8::12']


def test_blocklist_takes_priority_over_matching_rewrite() -> None:
    blocklist = BlockList(url='unused')
    blocklist.domains = frozenset({'denied.test.'})
    transformer = TransformerDNS(
        is_recursive=True,
        blocklist=blocklist,
        items=[RuleDNS(
            source=KeyDNS(name=r'api\.denied\.test\.', records='A'),
            target=KeyDNS(name='192.0.2.10', records='A'),
        )],
    )

    assert transformer.get(KeyDNS(name='api.denied.test.', records='A')) == BLACKHOLE


def test_recursive_rewrite_rejects_cycle_after_an_acyclic_prefix() -> None:
    transformer = TransformerDNS(
        is_recursive=True,
        blocklist=BlockList(url='unused'),
        items=[
            RuleDNS(KeyDNS(r'entry\.test\.', 'A'), KeyDNS('first.test.', 'CNAME')),
            RuleDNS(KeyDNS(r'first\.test\.', 'CNAME'), KeyDNS('second.test.', 'CNAME')),
            RuleDNS(KeyDNS(r'second\.test\.', 'CNAME'), KeyDNS('first.test.', 'CNAME')),
        ],
    )

    with pytest.raises(RewriteCircularLoopError):
        transformer.get(KeyDNS(name='entry.test.', records='A'))

    unrelated = KeyDNS(name='unrelated.test.', records='A')
    assert transformer.get(unrelated) is unrelated


def test_single_pass_leaves_unmatched_question_unchanged() -> None:
    transformer = TransformerDNS(
        is_recursive=False,
        blocklist=BlockList(url='unused'),
        items=[RuleDNS(KeyDNS(r'local\.test\.', 'A'), KeyDNS('192.0.2.10', 'A'))],
    )
    key = KeyDNS(name='local.test.', records='AAAA')

    assert transformer.get(key) is key


def test_single_pass_uses_explicit_default_for_unmatched_question() -> None:
    transformer = TransformerDNS(items=[], blocklist=BlockList(url='unused'), default=BLACKHOLE)

    assert transformer.get(KeyDNS(name='unmatched.test.', records='A')) == BLACKHOLE


def test_first_matching_rewrite_wins_even_if_later_pattern_is_longer() -> None:
    transformer = TransformerDNS(
        is_recursive=True,
        blocklist=BlockList(url='unused'),
        items=[
            RuleDNS(KeyDNS(r'local\.test\.', 'A'), KeyDNS('192.0.2.10', 'A')),
            RuleDNS(KeyDNS(r'local\.test\.', 'A|AAAA'), KeyDNS('192.0.2.20', 'A')),
        ],
    )

    assert transformer.get(KeyDNS(name='local.test.', records='A')) == KeyDNS('192.0.2.10', 'A')

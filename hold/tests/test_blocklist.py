from collections.abc import Iterator
from random import Random
from runpy import run_path
from unittest.mock import Mock, call

import httpx
import pytest

from corio import Path, caching, https
from corio.caching import Disk
from hold.blocklist import BlockList, HTTPClientBlocklist
from hold.constants import BLACKHOLE
from hold.paths import paths
from hold.transformer import KeyDNS, RuleDNS, TransformerDNS


def test_blocklist_cache_key_includes_url_and_limit(tmp_path):
    blocklist = BlockList(url="https://big.oisd.nl/rpz")
    disk = Disk(tmp_path)
    blocklist.disk = disk

    key = blocklist.download.__cache_key__(
        blocklist.url,
        blocklist.limit,
    )
    assert "https://big.oisd.nl/rpz" in repr(key)
    assert 0 in key

    disk[key] = ["cached.example."]
    assert blocklist.refresh() == frozenset({"cached.example."})


def test_blocklist_cache_keys_differ_by_configuration(tmp_path):
    disk = Disk(tmp_path)
    blocklists = [
        BlockList(url="https://small.oisd.nl/rpz", limit=0),
        BlockList(url="https://big.oisd.nl/rpz", limit=0),
        BlockList(url="https://big.oisd.nl/rpz", limit=100),
    ]

    for blocklist in blocklists:
        blocklist.disk = disk

    keys = {
        blocklist.download.__cache_key__(
            blocklist.url,
            blocklist.limit,
        )
        for blocklist in blocklists
    }
    assert len(keys) == len(blocklists)


def test_blocklist_matches_domains_and_subdomains():
    blocklist = BlockList(url="unused")
    blocklist.domains = frozenset({"blocked.example."})

    assert blocklist.get(KeyDNS(name="blocked.example.", records="A")) == BLACKHOLE
    assert blocklist.get(KeyDNS(name="a.b.blocked.example.", records="AAAA")) == BLACKHOLE
    assert blocklist.get(KeyDNS(name="BLOCKED.EXAMPLE.", records="CNAME")) == BLACKHOLE


def test_blocklist_returns_original_key_for_non_matches():
    blocklist = BlockList(url="unused")
    blocklist.domains = frozenset({"blocked.example."})
    allowed = KeyDNS(name="allowed.example.", records="A")
    unsupported = KeyDNS(name="blocked.example.", records="MX")

    assert blocklist.get(allowed) is allowed
    assert blocklist.get(unsupported) is unsupported


def test_refresh_atomically_replaces_domain_set():
    blocklist = BlockList(url="unused")
    blocklist.domains = frozenset({"old.example."})
    blocklist.download = lambda url, limit: ["NEW.EXAMPLE.", "new.example."]

    domains = blocklist.refresh()

    assert domains == frozenset({"new.example."})
    assert blocklist.domains is domains


def test_recursive_transform_checks_rewritten_names_against_blocklist():
    blocklist = BlockList(url="unused")
    blocklist.domains = frozenset({"blocked.example."})
    transformer = TransformerDNS(
        items=[
            RuleDNS(
                source=KeyDNS(name=r"alias\.example\.", records="A"),
                target=KeyDNS(name="blocked.example.", records="CNAME"),
            ),
        ],
        blocklist=blocklist,
        is_recursive=True,
    )

    result = transformer.get(KeyDNS(name="alias.example.", records="A"))

    assert result == BLACKHOLE


def test_refresh_replaces_blocklist_without_recompiling_transformer():
    blocklist = BlockList(url="unused")
    blocklist.download = lambda url, limit: ["blocked.example."]
    transformer = TransformerDNS(items=[], blocklist=blocklist)

    def fail_compile(*args, **kwargs):
        raise AssertionError("transformer should not be recompiled")

    transformer.compile = fail_compile

    count = transformer.refresh_blocklist()

    assert count == 1
    assert blocklist.domains == frozenset({"blocked.example."})


@pytest.fixture
def disk(tmp_path: Path) -> Iterator[Disk]:
    with Disk(tmp_path) as cache:
        yield cache


def test_parser_skips_metadata_and_counts_only_usable_rows() -> None:
    blocklist = BlockList(url='unused')
    text = """
      $ORIGIN test.
      @ SOA ns.test. hostmaster.test. 1 2 3 4 5
      *.wild.test CNAME .
      ; explanatory comment
      NS ns.test.

      FIRST.test   CNAME   .
      second.test	CNAME	.
      malformed-third-row
    """

    assert blocklist.get_domains(text, limit=2) == ['FIRST.test.', 'second.test.']
    with pytest.raises(ValueError):
        blocklist.get_domains(text, limit=0)


@pytest.mark.parametrize('bad_row', ['bare.test', 'a.test CNAME', 'a.test CNAME . extra'])
def test_malformed_refresh_is_atomic_and_does_not_poison_disk_cache(
    disk: Disk, monkeypatch: pytest.MonkeyPatch, bad_row: str,
) -> None:
    url = 'https://list.invalid/policy'
    response = httpx.Response(200, request=httpx.Request('GET', url), text=f'good.test CNAME .\n{bad_row}')
    corrected = httpx.Response(200, request=response.request, text='corrected.test CNAME .')
    client = Mock()
    client.get.side_effect = [response, corrected]
    monkeypatch.setattr(BlockList, 'CLIENT', client)
    blocklist = BlockList(url=url)
    blocklist.disk = disk
    old = frozenset({'old.test.'})
    blocklist.domains = old
    transformer = TransformerDNS(items=[], blocklist=blocklist)

    assert transformer.refresh_blocklist(clear=True) == 0
    assert blocklist.domains is old
    assert transformer.refresh_blocklist() == 1
    assert blocklist.domains == frozenset({'corrected.test.'})
    assert client.get.call_args_list == [call(url), call(url)]


def test_reset_refetches_only_its_own_download_and_preserves_active_domains(
    disk: Disk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = 'https://list.invalid/policy'
    request = httpx.Request('GET', url)
    old = httpx.Response(200, request=request, text='OLD.test CNAME .\nold.test CNAME .\nother.test CNAME .')
    unavailable = httpx.Response(503, request=request, text='not-a-domain.test CNAME .')
    new = httpx.Response(200, request=request, text='new.test CNAME .')
    client = Mock()
    client.get.side_effect = [old, old, unavailable, new]
    monkeypatch.setattr(BlockList, 'CLIENT', client)
    limited = BlockList(url=url, limit=1)
    unlimited = BlockList(url=url, limit=0)
    limited.disk = unlimited.disk = disk
    transformer = TransformerDNS(items=[], blocklist=limited)

    assert limited.refresh() == frozenset({'old.test.'})
    assert unlimited.refresh() == frozenset({'old.test.', 'other.test.'})
    assert transformer.refresh_blocklist() == 1
    assert client.get.call_count == 2

    assert transformer.refresh_blocklist(clear=True) == 0
    assert limited.domains == frozenset({'old.test.'})
    assert unlimited.refresh() == frozenset({'old.test.', 'other.test.'})
    assert client.get.call_count == 3

    assert transformer.refresh_blocklist() == 1
    assert limited.domains == frozenset({'new.test.'})
    assert client.get.call_args_list == [call(url)] * 4


def test_empty_download_is_cached_and_replaces_prior_blocklist(
    disk: Disk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = 'https://list.invalid/empty'
    client = Mock()
    client.get.return_value = httpx.Response(200, request=httpx.Request('GET', url), text=' ; comment only\n')
    monkeypatch.setattr(BlockList, 'CLIENT', client)
    blocklist = BlockList(url=url)
    blocklist.disk = disk
    blocklist.domains = frozenset({'obsolete.test.'})

    assert blocklist.refresh() == frozenset()
    assert blocklist.refresh() == frozenset()
    assert blocklist.domains == frozenset()
    client.get.assert_called_once_with(url)


def test_case_and_label_boundaries_with_seeded_names() -> None:
    generator = Random(721604)
    blocklist = BlockList(url='unused', target='alternative-target')
    blocklist.domains = frozenset({'blocked.test.'})
    for _ in range(100):
        prefix = '.'.join(generator.choices(['a', 'b2', 'c-3'], k=generator.randint(1, 6)))
        domain = ''.join(generator.choice([letter.upper(), letter]) for letter in 'blocked.test.')
        supported = generator.choice(['A', 'AAAA', 'CNAME'])
        blocked = KeyDNS(name=f'{prefix}.{domain}', records=supported)
        assert blocklist.get(blocked) == 'alternative-target', blocked

        for name, records in [
            (f'{prefix}x{domain}', supported),
            (f'{prefix}.{domain}extra.', supported),
            (f'{prefix}.{domain}', 'TXT'),
        ]:
            allowed = KeyDNS(name=name, records=records)
            assert blocklist.get(allowed) is allowed, allowed


def test_download_retry_is_bounded_and_limited_to_get() -> None:
    client = HTTPClientBlocklist()
    retry = client.retry
    assert retry.is_retryable_method('GET')
    assert not retry.is_retryable_method('POST')
    assert not retry.is_exhausted()
    assert retry.increment().is_exhausted()
    assert not retry.respect_retry_after_header


def test_ns_prefix_is_not_a_zone_directive(disk: Disk, monkeypatch: pytest.MonkeyPatch) -> None:
    url = 'https://list.invalid/policy'
    request = httpx.Request('GET', url)
    client = Mock()
    client.get.return_value = httpx.Response(200, request=request, text="""
        NS ns.test.
        ns ns2.test.
        NS1.denied.test CNAME .
        NS CNAME .
    """)
    monkeypatch.setattr(BlockList, 'CLIENT', client)
    blocklist = BlockList(url=url)
    blocklist.disk = disk

    assert blocklist.refresh() == frozenset({'ns1.denied.test.', 'ns.'})
    assert blocklist.get(KeyDNS(name='NS1.denied.test.', records='AAAA')) == BLACKHOLE


def test_blocklist_module_demo_downloads_and_clears_cache_offline(
    disk: Disk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_get = Mock()

    def get(url: str) -> httpx.Response:
        client_get(url)
        request = httpx.Request('GET', url)
        return httpx.Response(200, request=request, text='demo.test CNAME .')

    monkeypatch.setattr(https.Client, 'get', Mock(side_effect=get))
    monkeypatch.setattr(caching, 'Disk', Mock(return_value=disk))

    demo = run_path(str(paths.path / 'blocklist.py'), run_name='__main__')

    client_get.assert_called_once()
    assert demo['bl'].domains == frozenset({'demo.test.'})
    assert not disk

"""
Provider routing.

The design decision these pin: routing is EXPLICIT. The tempting alternative is
to try FMP and fall back to DART whenever it returns an empty profile, but
across ~14,000 companies that makes provenance unanswerable after the fact, and
it would silently reroute a ticker the day FMP has an outage - writing derived
metrics where published ones used to sit.
"""

import pytest

from app.services.provider import ProviderError
from app.services.providers import (
    DART,
    DATA_SOURCES,
    FMP,
    UnknownDataSource,
    describe,
    looks_korean,
    normalize_source,
    suggestion_for,
)


class TestNormalizeSource:
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_defaults_to_fmp(self, value):
        """FMP stays the default - DART is opt-in, never inherited."""
        assert normalize_source(value) == FMP

    @pytest.mark.parametrize("value,expected", [("dart", DART), ("DART", DART), (" Dart ", DART), ("fmp", FMP)])
    def test_accepts_known_sources_case_insensitively(self, value, expected):
        assert normalize_source(value) == expected

    def test_rejects_an_unknown_source(self):
        """A typo must fail loudly rather than quietly defaulting to FMP."""
        with pytest.raises(UnknownDataSource, match="bloomberg"):
            normalize_source("bloomberg")

    def test_unknown_source_is_a_provider_error(self):
        assert issubclass(UnknownDataSource, ProviderError)

    def test_every_declared_source_normalizes(self):
        assert {normalize_source(s) for s in DATA_SOURCES} == set(DATA_SOURCES)


class TestKoreanDetection:
    @pytest.mark.parametrize("ticker", ["054950.KQ", "005930.KS", "054950.kq", " 036540.KQ "])
    def test_recognises_korean_suffixes(self, ticker):
        assert looks_korean(ticker)

    @pytest.mark.parametrize("ticker", ["AAPL", "BRK.B", "0700.HK", "7203.T"])
    def test_leaves_other_markets_alone(self, ticker):
        assert not looks_korean(ticker)


class TestSuggestion:
    def test_suggests_dart_for_a_korean_ticker_that_fmp_missed(self):
        """
        A hint, not a reroute. FMP carries 448 of KOSDAQ's ~1,700 listings, so
        this is the likeliest reason an ingest came back empty.
        """
        hint = suggestion_for("054950.KQ", FMP)
        assert hint is not None and DART in hint

    def test_stays_quiet_for_a_non_korean_ticker(self):
        assert suggestion_for("AAPL", FMP) is None

    def test_stays_quiet_when_dart_was_already_the_source(self):
        """DART failing on a Korean ticker means it isn't listed, not wrong source."""
        assert suggestion_for("054950.KQ", DART) is None

    def test_suggests_mops_for_a_taiwanese_ticker_that_fmp_missed(self):
        from app.services.providers import MOPS

        hint = suggestion_for("7805.TWO", FMP)
        assert hint is not None and MOPS in hint
        assert suggestion_for("7805.TWO", MOPS) is None


class TestOpenProvider:
    async def test_dart_without_a_key_explains_how_to_get_one(self, monkeypatch):
        from app.config import get_settings
        from app.services import providers

        settings = get_settings()
        monkeypatch.setattr(settings, "dart_api_key", None)
        monkeypatch.setattr(providers, "get_settings", lambda: settings)

        with pytest.raises(ProviderError, match="opendart.fss.or.kr"):
            async with providers.open_provider(DART):
                pass

    async def test_fmp_provider_satisfies_the_protocol(self):
        from app.services.provider import StatementProvider
        from app.services.providers import open_provider

        async with open_provider(FMP) as client:
            assert isinstance(client, StatementProvider)

    async def test_mops_needs_no_key_and_satisfies_the_protocol(self):
        from app.services.mops_client import MOPSClient
        from app.services.provider import StatementProvider
        from app.services.providers import MOPS, open_provider

        async with open_provider(MOPS) as client:
            assert isinstance(client, MOPSClient)
            assert isinstance(client, StatementProvider)


def test_sources_are_described_for_the_ui():
    assert describe(FMP) and describe(DART)
    assert describe(FMP) != describe(DART)


class TestExchangeFallbacks:
    """
    FMP is the primary source everywhere; each exchange suffix may name ONE
    fallback for what FMP doesn't carry. A suffix with no entry gets FMP alone -
    which is why 1346.HK must not offer DART.
    """

    @pytest.mark.parametrize(
        "ticker,expected",
        [("054950.KQ", "KQ"), ("005930.KS", "KS"), ("1346.HK", "HK"), ("AAPL", ""), ("", ""), ("BRK.B", "B")],
    )
    def test_reads_the_exchange_suffix(self, ticker, expected):
        from app.services.providers import exchange_suffix

        assert exchange_suffix(ticker) == expected

    @pytest.mark.parametrize("ticker", ["054950.KQ", "005930.KS", "054950.kq"])
    def test_korean_exchanges_fall_back_to_dart(self, ticker):
        from app.services.providers import available_sources

        assert available_sources(ticker) == [FMP, DART]

    @pytest.mark.parametrize("ticker", ["AAPL", "7203.T", "BMW.DE", ""])
    def test_exchanges_without_a_fallback_get_fmp_alone(self, ticker):
        from app.services.providers import available_sources

        assert available_sources(ticker) == [FMP]

    def test_hong_kong_offers_its_own_sources_and_never_dart(self):
        """
        The original requirement, still enforced: Lever Style must never offer
        DART, which covers Korean filings only. It offers two fallbacks of its
        own - HKEXnews for the filings themselves, Yahoo as the shallower but
        complete alternative - neither of them a coverage gap fix, since FMP
        covers HKEX thoroughly.
        """
        from app.services.providers import HKEX, YAHOO, available_sources

        assert available_sources("1346.HK") == [FMP, HKEX, YAHOO]
        assert DART not in available_sources("1346.HK")

    def test_milan_offers_yahoo_for_listings_fmp_lacks(self):
        """FMP has no profile at all for GM.MI; Yahoo is the way in, and DART never is."""
        from app.services.providers import YAHOO, available_sources

        assert available_sources("GM.MI") == [FMP, YAHOO]
        assert DART not in available_sources("GM.MI")

    @pytest.mark.parametrize("ticker", ["7805.TWO", "2330.TW", "2330.tw", " 6488.TWO "])
    def test_taiwan_offers_mops_then_yahoo(self, ticker):
        """
        TWSE (.TW) and TPEx (.TWO) alike: MOPS is the filings themselves and
        reads back to 2013; Yahoo is four years but quicker. FMP has nothing at
        all for 7805.TWO.
        """
        from app.services.providers import MOPS, YAHOO, available_sources

        assert available_sources(ticker) == [FMP, MOPS, YAHOO]

    def test_mops_stays_taiwan_only(self):
        from app.services.providers import MOPS, available_sources, looks_taiwanese

        for ticker in ("054950.KQ", "1346.HK", "GM.MI", "AAPL"):
            assert MOPS not in available_sources(ticker)
            assert not looks_taiwanese(ticker)

    def test_an_exchange_may_have_several_fallbacks(self):
        """Ordered best first, with FMP always ahead of all of them."""
        from app.services.providers import available_sources

        sources = available_sources("1346.HK")
        assert sources[0] == FMP
        assert len(sources) > 2

    def test_dart_stays_korea_only(self):
        """Adding Yahoo must not widen what DART claims to serve."""
        from app.services.providers import FALLBACK_BY_SUFFIX, looks_korean

        assert {s for s, providers in FALLBACK_BY_SUFFIX.items() if DART in providers} == {"KQ", "KS"}
        assert not looks_korean("1346.HK")

    def test_fmp_is_always_first(self):
        from app.services.providers import available_sources

        for ticker in ("054950.KQ", "1346.HK", "AAPL"):
            assert available_sources(ticker)[0] == FMP

    @pytest.mark.parametrize(
        "ticker,source,allowed",
        [
            ("054950.KQ", "dart", True),
            ("054950.KQ", "fmp", True),
            ("1346.HK", "fmp", True),
            ("1346.HK", "dart", False),
            ("AAPL", "dart", False),
        ],
    )
    def test_availability_is_enforceable(self, ticker, source, allowed):
        """
        The dropdown hides unavailable sources, but a posted form is not obliged
        to have used the dropdown - so the server checks too.
        """
        from app.services.providers import is_source_available

        assert is_source_available(ticker, source) is allowed

    def test_korean_suffixes_track_dart_only(self):
        """
        So `suggestion_for` and the dropdown can't disagree about what DART
        covers - and so adding a non-Korean fallback doesn't silently make
        `looks_korean` true for it, which is exactly what happened when Yahoo
        was added and this derived from every entry.
        """
        from app.services.providers import FALLBACK_BY_SUFFIX, KOREAN_SUFFIXES

        assert set(KOREAN_SUFFIXES) == {f".{s}" for s, providers in FALLBACK_BY_SUFFIX.items() if DART in providers}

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
        with pytest.raises(UnknownDataSource, match="yahoo"):
            normalize_source("yahoo")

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


def test_sources_are_described_for_the_ui():
    assert describe(FMP) and describe(DART)
    assert describe(FMP) != describe(DART)

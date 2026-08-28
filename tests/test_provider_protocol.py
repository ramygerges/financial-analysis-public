"""
Pins the provider seam.

`StatementProvider` was extracted from `FMPClient`, so the risk isn't that a new
provider fails to implement it - a missing method is an obvious AttributeError
the first time it runs. The risk is the reverse: someone adds a method to
`FMPClient` and calls it from `ingest_ticker`, which type-checks fine against
the Protocol at author time but blows up for every other provider at runtime.

So these tests assert the Protocol and the ingestion path agree about the
surface, in both directions.
"""

import inspect

import pytest

from app.services import ingestion
from app.services.fmp_client import FMPClient, FMPError, FMPRateLimited
from app.services.provider import ProviderError, StatementProvider

PROTOCOL_METHODS = {
    "get_company_profile",
    "get_income_statements",
    "get_balance_sheets",
    "get_cash_flow_statements",
    "get_key_metrics",
    "get_advanced_dcf",
}


def test_protocol_surface_is_what_ingestion_expects():
    declared = {name for name in vars(StatementProvider) if not name.startswith("_")}
    assert declared == PROTOCOL_METHODS


def test_fmp_client_satisfies_the_protocol():
    assert isinstance(FMPClient("test-key"), StatementProvider)


@pytest.mark.parametrize("method", sorted(PROTOCOL_METHODS))
def test_every_protocol_method_is_async(method):
    """`ingest_ticker` gathers these - a sync implementation would break it."""
    assert inspect.iscoroutinefunction(getattr(FMPClient, method))


@pytest.mark.parametrize("method", sorted(PROTOCOL_METHODS))
def test_fmp_client_signatures_match_the_protocol(method):
    assert inspect.signature(getattr(FMPClient, method)).parameters.keys() == (
        inspect.signature(getattr(StatementProvider, method)).parameters.keys()
    )


# Capabilities a provider MAY offer. Each must be reached through a hasattr
# guard, so a provider without it still ingests - they enrich diagnostics, they
# are not part of the contract.
OPTIONAL_METHODS = {"explain_unmapped"}


def test_ingest_ticker_only_calls_protocol_methods():
    """
    The guard that matters: `ingest_ticker` must not reach for anything outside
    the Protocol, or it silently becomes FMP-only again.

    `screen_stocks` is the deliberate exception and lives in
    `discover_new_tickers`, which stays typed to `FMPClient` - see its docstring.
    """
    source = inspect.getsource(ingestion.ingest_ticker)
    called = {name.split("(")[0] for name in source.split("client.")[1:]}
    assert called <= PROTOCOL_METHODS | OPTIONAL_METHODS


@pytest.mark.parametrize("method", sorted(OPTIONAL_METHODS))
def test_optional_methods_are_hasattr_guarded(method):
    """
    An optional capability called unguarded is just a Protocol method with worse
    documentation - it would break every provider that doesn't implement it.
    """
    source = inspect.getsource(ingestion.ingest_ticker)
    assert f'hasattr(client, "{method}")' in source


def test_fmp_client_does_not_implement_the_optional_methods():
    """Which is the point: ingestion must work without them."""
    assert not any(hasattr(FMPClient("k"), method) for method in OPTIONAL_METHODS)


def test_screen_stocks_is_not_part_of_the_protocol():
    assert "screen_stocks" not in PROTOCOL_METHODS
    assert hasattr(FMPClient, "screen_stocks")


def test_fmp_error_is_catchable_generically():
    """
    `ingest_ticker` catches `ProviderError` to turn a source failure into a
    failed IngestionResult. FMP's non-retryable errors flow through that branch.
    """
    assert issubclass(FMPError, ProviderError)


def test_rate_limiting_is_deliberately_not_a_provider_error():
    """
    `FMPRateLimited` stays outside the hierarchy on purpose. It's the signal
    tenacity retries on, and a 429 that survives four backoffs is an operational
    problem, not a "this provider can't serve this ticker" answer - so it falls
    to `ingest_ticker`'s generic handler, which logs a traceback rather than
    quietly recording a one-line error on the result.
    """
    assert not issubclass(FMPRateLimited, ProviderError)


def test_ingestion_catches_the_shared_error_type():
    assert "except ProviderError" in inspect.getsource(ingestion.ingest_ticker)

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application configuration, loaded from the environment / .env file.

    Unlike the old app's scattered `os.getenv(...)` calls (which silently pass
    `None` into the MySQL driver on a missing var and fail deep inside it),
    required fields here have no default: a missing one fails fast at startup
    with a clear pydantic validation error.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    db_host: str
    db_port: int = 3306
    db_user: str
    db_password: str
    db_name: str

    # Optional so the app runs without one - the Docker demo ships no key. Every
    # page reading stored statements works without it; fetching from FMP says
    # a key is needed (`providers.fmp_api_key`) instead of failing on a 401.
    financial_modeling_prep_api_key: str | None = None

    # The Docker demo (docker-compose.yml): a banner on every page saying the
    # companies are fictional, and their prices made up to match
    # (app/demo_data.py) instead of asked of Yahoo, which has never heard of them.
    demo_mode: bool = False

    # OpenDART (opendart.fss.or.kr) supplies statements for Korean listings FMP
    # doesn't carry - its KOSDAQ coverage is 448 of roughly 1,700. Optional:
    # leave it unset and FMP-only ingestion works exactly as before.
    dart_api_key: str | None = None
    dart_timeout_seconds: float = 30.0
    # The corp-code archive is ~3.6MB and needs far longer than a statement call;
    # a 15s budget truncates it mid-download into an unopenable zip.
    dart_corp_code_timeout_seconds: float = 300.0
    krx_timeout_seconds: float = 15.0
    yahoo_timeout_seconds: float = 20.0
    # HKEX filings are multi-megabyte PDFs, so this is far longer than the rest.
    hkex_timeout_seconds: float = 90.0
    # MOPS (Taiwan) throttles each connection to ~20KB/s, so one ~650KB quarterly
    # report takes about thirty seconds - longer while others share the link.
    # Reports download this many at a time; MOPS blocks clients that ask faster.
    mops_timeout_seconds: float = 180.0
    mops_concurrency: int = 4

    # Claude, through Anthropic's API, answers a business analysis's questions
    # straight into their answer boxes (app/services/claude_answers.py).
    # Optional like the DART key: without one, Answer with Claude says a key is
    # needed and everything else works as before. The model and how hard it
    # thinks can be changed here; lower effort is cheaper and quicker.
    # CLAUDE_ANSWERS_ rather than plain CLAUDE_: Claude Code sets CLAUDE_EFFORT
    # in the shells it runs, and the app must not answer to that.
    anthropic_api_key: str | None = None
    claude_answers_model: str = "claude-opus-5-5"
    claude_answers_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"

    secret_key: str = "dev-secret-key-change-in-production"
    app_port: int = 8000

    # Upper bound on concurrent in-flight FMP requests during bulk ingestion
    # (Populate Companies). Keeps the app a well-behaved API client instead of
    # firing an unbounded burst of requests per screener result.
    fmp_concurrency: int = 5
    fmp_timeout_seconds: float = 15.0

    @property
    def database_url(self) -> str:
        return (
            f"mysql+pymysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

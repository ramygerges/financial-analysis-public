from functools import lru_cache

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

    financial_modeling_prep_api_key: str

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

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# core -> meridian -> src -> <repo root>
ROOT_DIR = Path(__file__).resolve().parents[3]


def _val(s: SecretStr | None) -> str:
    return s.get_secret_value().strip() if s else ""


def _csv(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


class Settings(BaseSettings):
    """Environment-driven config. Field names match env vars (case-insensitive)."""

    model_config = SettingsConfigDict(env_file=str(ROOT_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: float = 20.0

    meridian_db_path: str = "data/meridian.db"
    meridian_runbooks_dir: str = "data/runbooks"
    meridian_log_level: str = "INFO"
    meridian_metrics_interval_seconds: float = 5.0
    meridian_stdio_scopes: str = "ops:read,ops:write,ops:admin"

    meridian_http_host: str = "127.0.0.1"
    meridian_http_port: int = 8000
    meridian_allowed_hosts: str = "localhost,127.0.0.1"
    meridian_allowed_origins: str = ""
    meridian_rate_limit_per_minute: int = 120
    meridian_read_token: SecretStr | None = None
    meridian_write_token: SecretStr | None = None
    meridian_admin_token: SecretStr | None = None

    @staticmethod
    def _abs(p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else ROOT_DIR / path

    @property
    def db_path(self) -> Path:
        return self._abs(self.meridian_db_path)

    @property
    def runbooks_dir(self) -> Path:
        return self._abs(self.meridian_runbooks_dir)

    @property
    def openai_key(self) -> str:
        return _val(self.openai_api_key)

    @property
    def has_openai(self) -> bool:
        return bool(self.openai_key)

    @property
    def stdio_scope_list(self) -> list[str]:
        return _csv(self.meridian_stdio_scopes)

    @property
    def allowed_hosts(self) -> list[str]:
        return _csv(self.meridian_allowed_hosts)

    @property
    def allowed_origins(self) -> list[str]:
        return _csv(self.meridian_allowed_origins)

    def token_table(self) -> list[tuple[bytes, str, frozenset[str]]]:
        r, w, a = "ops:read", "ops:write", "ops:admin"
        rows = (
            ("reader", self.meridian_read_token, (r,)),
            ("writer", self.meridian_write_token, (r, w)),
            ("admin", self.meridian_admin_token, (r, w, a)),
        )
        return [(_val(t).encode(), n, frozenset(s)) for n, t, s in rows if _val(t)]

    def secrets_to_redact(self) -> list[str]:
        vals = [self.openai_key, _val(self.meridian_read_token), _val(self.meridian_write_token), _val(self.meridian_admin_token)]
        return [v for v in vals if v]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

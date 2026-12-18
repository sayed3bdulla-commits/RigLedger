"""Process configuration from environment variables / .env.

Only infrastructure and secrets live here. Business settings (tariffs, FX rates, fee
rates, ownership) are effective-dated rows in the database so history is preserved.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_INSECURE_SECRETS = {"", "change-me", "changeme", "secret", "dev-secret-key-not-for-production"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "GPU Mining & Rental Platform"

    secret_key: SecretStr = SecretStr("dev-secret-key-not-for-production")
    database_url: str = "postgresql+psycopg://gpu:gpu@127.0.0.1:5433/gpu_dev"

    # Public URL the dashboard is served from, e.g. https://gpu.example.com
    public_base_url: str = "http://localhost:8000"
    # Host header allow-list (production). Comma separated in env.
    allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1"]
    )
    # Only needed if the SPA is served from a different origin than the API.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # A new install's accounting timezone (migration 0002 seeds it); later changed in Settings.
    default_timezone: str = "Asia/Bahrain"
    # The local currency electricity is priced in, beside USD. Its rate to USD is the editable
    # FX row the database keeps under the code "BHD" (the column values stay "BHD" so stored
    # history keeps its meaning); these only name it on invoices and in the UI.
    local_currency: str = "BHD"
    local_currency_label_ar: str = "د.ب"
    local_currency_name_en: str = "Bahraini dinars"
    local_currency_name_ar: str = "الدينار البحريني"
    # One thousandth of the currency (fils); empty hides the sub-unit on invoices.
    local_currency_subunit_en: str = "fils"
    local_currency_subunit_ar: str = "فلس"
    enable_api_docs: bool = True

    # Sessions & login throttling
    session_idle_minutes: int = Field(default=720, ge=5)  # 12 h without activity
    session_absolute_hours: int = Field(default=168, ge=1)  # 7 days max
    require_action_password: bool = True  # every change needs the user's own action password
    session_remember_days: int = Field(default=90, ge=1)  # "stay signed in", renewed while in use
    login_window_minutes: int = Field(default=15, ge=1)
    login_max_failures_per_user: int = Field(default=5, ge=1)
    login_max_failures_per_ip: int = Field(default=20, ge=1)
    password_min_length: int = Field(default=12, ge=8)

    # Platform credentials (Phase 6). Never exposed to the frontend.
    clore_api_key: SecretStr | None = None
    kryptex_addresses: str = ""  # "coin:address,coin:address" — public addresses, no key
    market_enabled: bool = True  # read the public GPU marketplaces hourly (services/market.py)
    # Where the worker leaves the token for the telemetry agent on this same machine.
    local_agent_token_file: str = ""

    @field_validator("allowed_hosts", "cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @field_validator("default_timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {v!r}") from exc
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production":
            secret = self.secret_key.get_secret_value()
            if secret in _INSECURE_SECRETS or len(secret) < 32:
                raise ValueError("SECRET_KEY must be set to a random value of 32+ characters")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("PUBLIC_BASE_URL must use https:// in production")
            if "*" in self.allowed_hosts:
                raise ValueError("ALLOWED_HOSTS must list explicit host names in production")
        return self

    @property
    def local_currency_names(self) -> dict[str, str]:
        """The local currency's names for invoices and the UI."""
        return {"code": self.local_currency, "label_ar": self.local_currency_label_ar,
                "name_en": self.local_currency_name_en, "name_ar": self.local_currency_name_ar,
                "subunit_en": self.local_currency_subunit_en,
                "subunit_ar": self.local_currency_subunit_ar}

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def session_cookie_name(self) -> str:
        # "__Host-" prefix: browser enforces Secure, Path=/ and no Domain (prod only, since
        # it requires HTTPS).
        return "__Host-gpu_session" if self.is_production else "gpu_session"

    @property
    def trusted_origins(self) -> set[str]:
        """Origins allowed to send state-changing requests (checked when Origin is sent)."""
        origins = {self.public_base_url.rstrip("/"), *(o.rstrip("/") for o in self.cors_origins)}
        if not self.is_production:
            origins |= {"http://localhost:5173", "http://127.0.0.1:5173"}  # Vite dev server
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()

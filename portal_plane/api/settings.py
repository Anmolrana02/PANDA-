"""Portal API settings, read from the environment (spec P1 Part A2).

Error messages name the setting, never its value. The database URL holds a
password, so it is a SecretStr and never appears in repr or logs.
"""

import os
from collections.abc import Mapping
from typing import Self

from pydantic import BaseModel, ConfigDict, SecretStr

__all__ = ["DEFAULT_REPORT_GRACE_SECONDS", "PortalConfigError", "PortalSettings"]

DEFAULT_REPORT_GRACE_SECONDS = 300  # guide 13.3: five-minute grace
_PSYCOPG_SCHEME = "postgresql+psycopg://"
_PLAIN_SCHEMES = ("postgresql://", "postgres://")


class PortalConfigError(ValueError):
    """A portal setting is missing or wrong. Names the setting, never its value."""


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise PortalConfigError(f"set {name}")
    return value


def _grace_seconds(environ: Mapping[str, str]) -> int:
    name = "PANDA_REPORT_GRACE_SECONDS"
    text = environ.get(name, "").strip()
    if not text:
        return DEFAULT_REPORT_GRACE_SECONDS
    if not text.isdigit():
        raise PortalConfigError(f"{name} must be a whole number of seconds, 0 or more")
    return int(text)


class PortalSettings(BaseModel):
    """Everything the portal API reads from the environment."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    database_url: SecretStr
    representation: str
    reviewer: str
    report_grace_seconds: int = DEFAULT_REPORT_GRACE_SECONDS

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the settings; a missing or blank required one raises PortalConfigError."""
        return cls(
            database_url=SecretStr(_required(environ, "DATABASE_URL")),
            representation=_required(environ, "PANDA_REPRESENTATION"),
            reviewer=_required(environ, "PANDA_DEMO_REVIEWER"),
            report_grace_seconds=_grace_seconds(environ),
        )

    def sqlalchemy_url(self) -> str:
        """The database URL for SQLAlchemy with psycopg 3 (a secret: never log it)."""
        return to_sqlalchemy_url(self.database_url.get_secret_value())


def to_sqlalchemy_url(url: str) -> str:
    """`postgresql://...` (psycopg style) -> `postgresql+psycopg://...`; others unchanged."""
    for scheme in _PLAIN_SCHEMES:
        if url.startswith(scheme):
            return _PSYCOPG_SCHEME + url[len(scheme) :]
    return url

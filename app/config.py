"""Settings read from environment variables. The admin password is never read."""

import os
import re
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, ValidationError


class Settings(BaseModel):
    # Database. SecretStr keeps passwords and keys out of logs and error messages.
    db_host: str = "db"
    db_port: int = 5432
    agent_database: str = "agentdb"  # the tests use agentdb_test instead
    monitor_password: SecretStr = SecretStr("")
    change_password: SecretStr = SecretStr("")
    app_password: SecretStr = SecretStr("")
    agent_password: SecretStr = SecretStr("")

    # API keys for people who use the system.
    viewer_api_key: SecretStr = SecretStr("")
    approver_api_key: SecretStr = SecretStr("")

    # AI model. "fake" works offline and is used by the tests.
    # "custom" is any provider with an OpenAI-style API.
    llm_provider: Literal["custom", "fake"] = "custom"
    llm_base_url: str = ""
    llm_model: str = "cc/claude-haiku-5-5"
    llm_api_key: SecretStr = SecretStr("")
    # Runbook search: Gemini embeddings (the chat provider has none).
    google_api_key: SecretStr = SecretStr("")
    embedding_model: str = "gemini-embedding-2"
    embedding_dim: int = Field(768, gt=0, le=2000)

    # Optional: disk numbers of Amazon RDS (app/cloudwatch.py). The names are our own, so that
    # no Amazon library picks this key up by itself.
    cloudwatch_access_key: SecretStr = SecretStr("")
    cloudwatch_secret_key: SecretStr = SecretStr("")

    # Look for trouble every minute and open a case. Off: each case is a paid model call.
    watcher: bool = False


def get_settings() -> Settings:
    """Each setting comes from the environment variable with its name in capitals."""
    values = {}
    for name in Settings.model_fields:
        if os.environ.get(name.upper()):  # an empty line in .env means the default
            values[name] = os.environ[name.upper()]
    return Settings(**values)


# --- other databases ---------------------------------------------------------
# shopdb is the lab. Any other PostgreSQL database is listed in .env and only read:
#   OTHER_DATABASES=crm
#   DB_CRM_HOST=...   _DATABASE and _PASSWORD; db/connect.sh makes the logins
#   Optional: _READER_PASSWORD, _CHANGE_PASSWORD, _PORT, _SSLMODE, _SSLROOTCERT, and
#   _USER, _READER_USER and _CHANGE_USER for logins with other names.

CERTIFICATES = "/etc/ssl/certs/ca-certificates.crt"
RDS_CERTIFICATES = "/opt/certs/rds-global-bundle.pem"  # put there by the Dockerfile
NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")


class OtherDatabase(BaseModel):
    name: str
    host: str = Field(min_length=1)
    port: int = 5432
    database: str = Field(min_length=1)
    user: str = Field(min_length=1)
    password: SecretStr
    # verify-full: encrypted, and the server must prove who it is.
    sslmode: Literal["disable", "require", "verify-ca", "verify-full"] = "verify-full"
    sslrootcert: str = CERTIFICATES
    # A second login for the SQL box. Without it, this database has no SQL box.
    reader_user: str = ""
    reader_password: SecretStr = SecretStr("")
    # A third login that may make changes. Without it, this database is only read.
    change_user: str = ""
    change_password: SecretStr = SecretStr("")


def get_other_databases() -> dict[str, OtherDatabase | str]:
    """Each listed name with its settings, or with text that says what is wrong."""
    found = {}
    for name in os.environ.get("OTHER_DATABASES", "").lower().replace(" ", "").split(","):
        if not name:
            continue
        if not NAME.fullmatch(name) or name == "shopdb":
            found[name] = "this name cannot be used: small letters, digits and _ only"
            continue
        prefix = f"DB_{name.upper()}_"
        values = {field: os.environ[prefix + field.upper()]
                  for field in OtherDatabase.model_fields
                  if os.environ.get(prefix + field.upper())}
        # The names that db/other_database.sql gives. A reader or change login exists only when
        # its password is set.
        values.setdefault("user", "querymind_monitor")
        for role in ("reader", "change"):
            if f"{role}_password" in values:
                values.setdefault(f"{role}_user", f"querymind_{role}")
        if values.get("host", "").lower().endswith(".rds.amazonaws.com"):
            values.setdefault("sslrootcert", RDS_CERTIFICATES)
        try:
            other = OtherDatabase(**(values | {"name": name}))
            # The monitoring login sees other people's queries; the SQL box would show them.
            found[name] = other
            if other.reader_user == other.user:
                found[name] = f"{prefix}READER_USER must be a different login"
            elif other.change_user and other.change_user in (other.user, other.reader_user):
                found[name] = f"{prefix}CHANGE_USER must be a different login"
        except ValidationError as error:
            # Only the names of the settings: the values can be secret.
            wrong = sorted({prefix + str(item["loc"][0]).upper() for item in error.errors()})
            found[name] = f"check these settings in .env: {', '.join(wrong)}"
    return found

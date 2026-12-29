"""Settings read from environment variables. The admin password is never read."""

import os
from typing import Literal

from pydantic import BaseModel, Field, SecretStr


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

    # Look for trouble every minute and open a case. Off: each case is a paid model call.
    watcher: bool = False


def get_settings() -> Settings:
    """Each setting comes from the environment variable with its name in capitals."""
    values = {}
    for name in Settings.model_fields:
        if os.environ.get(name.upper()):  # an empty line in .env means the default
            values[name] = os.environ[name.upper()]
    return Settings(**values)

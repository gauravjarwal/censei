"""Settings, read from environment variables or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    # extra="ignore" and hide_input_in_errors are for safety: a malformed line in .env must
    # never be quoted in a validation error, because that line may be an API key.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    data_dir: Path = Path("data")
    model_dir: Path = Path("data/models")
    """Where the embedding model is kept after its first download."""

    skills_dir: Path = Path("skills")
    workspace_dir: Path = Path("workspace")
    """The agent's files, one folder for each conversation."""
    sandbox_socket: Path = Path("/run/sandbox/sandbox.sock")

    demo_user: bool = True
    """A shared account, so that anyone can try the system without registering."""
    demo_email: str = "demo@example.com"
    demo_password: SecretStr = SecretStr("census-demo")

    questions_per_minute: int = Field(default=20, ge=1)
    """For each user. The demo account counts as one user."""

    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "censei"
    postgres_user: str = "censei"
    postgres_password: SecretStr = SecretStr("censei")

    anthropic_api_key: SecretStr | None = None
    nvidia_api_key: SecretStr | None = None

    claude_model: str = "claude-haiku-5-5"
    nvidia_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    nvidia_backup_model: str | None = "qwen/qwen4-35b-a3b"
    """NVIDIA limits each free model separately, so this one can answer when the first can't."""

    @field_validator("anthropic_api_key", "nvidia_api_key")
    @classmethod
    def blank_means_missing(cls, key: SecretStr | None) -> SecretStr | None:
        """`.env.example` has empty entries, and an empty key is not a key."""
        return key if key and key.get_secret_value().strip() else None

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

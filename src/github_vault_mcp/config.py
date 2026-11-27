from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_db_path() -> Path:
    return Path.home() / ".local" / "share" / "github-vault-mcp" / "vault.db"


class VaultSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    db_path: Path = Field(
        default_factory=default_db_path, validation_alias="VAULT_DB_PATH"
    )
    github_token: str | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    github_user: str = Field(
        default="carvalhocaio", validation_alias="VAULT_GITHUB_USER"
    )
    include_forks: bool = Field(default=False, validation_alias="VAULT_INCLUDE_FORKS")
    auto_sync_hours: float = Field(
        default=6.0, validation_alias="VAULT_AUTO_SYNC_HOURS"
    )
    max_file_size_bytes: int = 150 * 1024
    max_concurrency: int = 10

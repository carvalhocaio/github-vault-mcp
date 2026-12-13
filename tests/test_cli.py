import runpy
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from github_vault_mcp import cli
from github_vault_mcp.config import default_db_path
from github_vault_mcp.domain.exceptions import GitHubAuthError
from github_vault_mcp.domain.models import SyncSummary


def test_cli_sync_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))
    monkeypatch.setattr(
        "github_vault_mcp.cli.resolve_github_token",
        lambda _fallback=None: "test-token",
    )

    async def fake_sync(
        self: object,
        force: bool = False,
        progress_callback: object = None,
    ) -> SyncSummary:
        if callable(progress_callback):
            progress_callback(f"sync  repo (force={force})")
        return SyncSummary(
            synced_repos=1,
            skipped_repos=2,
            pruned_repos=1,
            indexed_files=10,
            duration_seconds=0.12,
        )

    monkeypatch.setattr("github_vault_mcp.cli.SyncService.sync", fake_sync)

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["sync", "--force"])

    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "synced=1, skipped=2, pruned=1, files=10, duration=0.12s" in captured.out
    assert "force=True" in captured.err


def test_cli_sync_vault_error_exits_with_1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))

    def fake_resolve(_fallback: str | None = None) -> str:
        raise GitHubAuthError("Missing token")

    monkeypatch.setattr("github_vault_mcp.cli.resolve_github_token", fake_resolve)

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["sync"])

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "Error: Missing token" in captured.err


def test_cli_default_runs_mcp_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_server = MagicMock()
    monkeypatch.setattr(
        "github_vault_mcp.cli.create_mcp_server",
        lambda: fake_server,
    )

    cli.main([])

    fake_server.run.assert_called_once_with(transport="stdio")


def test_cli_module_entrypoint_and_default_db_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert default_db_path().name == "vault.db"

    fake_server = MagicMock()
    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.create_mcp_server",
        lambda: fake_server,
    )
    monkeypatch.setattr(sys, "argv", ["github-vault-mcp"])

    runpy.run_module("github_vault_mcp.cli", run_name="__main__")
    fake_server.run.assert_called_once_with(transport="stdio")


def test_cli_version_flag(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("github_vault_mcp.cli.version", lambda _pkg: "1.0.0")

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == "github-vault-mcp 1.0.0"


def test_cli_version_flag_fallback_when_uninstalled(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def raise_not_found(_pkg: str) -> str:
        raise PackageNotFoundError("github-vault-mcp")

    monkeypatch.setattr("github_vault_mcp.cli.version", raise_not_found)

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["-V"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == "github-vault-mcp 0.0.0+dev"

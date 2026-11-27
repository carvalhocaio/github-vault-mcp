import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.exceptions import SyncInProgressError
from github_vault_mcp.domain.models import (
    IndexedFile,
    RepositoryMetadata,
    SyncSummary,
)
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore
from github_vault_mcp.interfaces.mcp.server import build_lifespan, create_mcp_server


def _seed_store(db_path: Path) -> None:
    store = SQLiteVaultStore(db_path)
    store.replace_repository_files(
        RepositoryMetadata(
            name="karasu-eval",
            full_name="carvalhocaio/karasu-eval",
            description="LLM evaluation framework",
            topics=["llm", "eval"],
            default_branch="main",
            html_url="https://github.com/carvalhocaio/karasu-eval",
            pushed_at="2026-11-25T10:00:00Z",
            updated_at="2026-11-25T10:00:00Z",
        ),
        [
            IndexedFile(
                repo_name="karasu-eval",
                file_path="README.md",
                sha="s1",
                size_bytes=40,
                content="# karasu-eval\nRubric evaluation tool.",
            ),
            IndexedFile(
                repo_name="karasu-eval",
                file_path="src/runner.py",
                sha="s2",
                size_bytes=50,
                content="def run_eval():\n    return 'ok'\n",
            ),
        ],
    )


def _parse_tool_payload(result: Any) -> dict[str, Any]:
    content_blocks = result[0] if isinstance(result, tuple) else result
    text = content_blocks[0].text
    return json.loads(text)


async def test_mcp_tools_and_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "vault.db"
    _seed_store(db_path)

    mcp = create_mcp_server(VaultSettings(db_path=db_path))

    tools = await mcp.list_tools()
    tool_names = {tool.name for tool in tools}
    assert tool_names == {
        "search_my_repositories",
        "get_project_blueprint",
        "read_repository_file",
        "sync_repositories",
    }

    search_raw = await mcp.call_tool("search_my_repositories", {"query": "karasu-eval"})
    search_data = _parse_tool_payload(search_raw)
    assert search_data["count"] >= 1
    assert search_data["results"][0]["repo_name"] == "karasu-eval"

    blueprint_raw = await mcp.call_tool(
        "get_project_blueprint", {"repo_name": "karasu-eval"}
    )
    blueprint_data = _parse_tool_payload(blueprint_raw)
    assert blueprint_data["repository"]["name"] == "karasu-eval"
    assert "Rubric evaluation tool." in blueprint_data["readme_content"]

    file_raw = await mcp.call_tool(
        "read_repository_file",
        {
            "repo_name": "karasu-eval",
            "file_path": "src/runner.py",
            "start_line": 1,
            "end_line": 2,
        },
    )
    file_data = _parse_tool_payload(file_raw)
    assert "def run_eval():" in file_data["content"]

    async def fake_sync(self: object, force: bool = False) -> SyncSummary:
        return SyncSummary(
            synced_repos=2,
            skipped_repos=1,
            indexed_files=15,
            duration_seconds=0.42,
        )

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        lambda _fallback=None: "test-token",
    )
    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.SyncService.sync",
        fake_sync,
    )
    sync_raw = await mcp.call_tool("sync_repositories", {"force": False})
    sync_data = _parse_tool_payload(sync_raw)
    assert sync_data["synced_repos"] == 2
    assert sync_data["indexed_files"] == 15

    prompts = await mcp.list_prompts()
    assert {prompt.name for prompt in prompts} == {"plan_with_personal_vault"}

    prompt_result = await mcp.get_prompt(
        "plan_with_personal_vault",
        {"task_description": "Design a new CI evaluation pipeline"},
    )
    prompt_text = str(prompt_result.messages[0].content)
    assert "search_my_repositories" in prompt_text
    assert "get_project_blueprint" in prompt_text
    assert "Context7" in prompt_text


async def test_lifespan_triggers_background_sync_when_expired_or_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "vault.db"
    settings = VaultSettings(db_path=db_path, auto_sync_hours=6.0)
    store = SQLiteVaultStore(db_path)
    mcp = create_mcp_server(settings)

    sync_calls = 0

    async def fake_sync(self: object, force: bool = False) -> SyncSummary:
        nonlocal sync_calls
        sync_calls += 1
        return SyncSummary(
            synced_repos=1,
            skipped_repos=0,
            pruned_repos=0,
            indexed_files=3,
            duration_seconds=0.05,
        )

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        lambda _fallback=None: "test-token",
    )
    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.SyncService.sync",
        fake_sync,
    )

    # 1. Never synced -> triggers background sync
    lifespan = build_lifespan(store, settings)
    async with lifespan(mcp):
        await asyncio.sleep(0.05)

    assert sync_calls == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Background sync complete" in captured.err

    # 2. Fresh sync -> skips background sync
    store.set_last_global_sync_at(datetime.now(UTC) - timedelta(hours=1))
    async with lifespan(mcp):
        await asyncio.sleep(0.05)

    assert sync_calls == 1

    # 3. Expired sync -> triggers background sync again
    store.set_last_global_sync_at(datetime.now(UTC) - timedelta(hours=7))
    async with lifespan(mcp):
        await asyncio.sleep(0.05)

    assert sync_calls == 2

    # 4. auto_sync_hours=0 disables auto-sync even when expired
    disabled_settings = VaultSettings(db_path=db_path, auto_sync_hours=0.0)
    disabled_lifespan = build_lifespan(store, disabled_settings)
    async with disabled_lifespan(mcp):
        await asyncio.sleep(0.05)

    assert sync_calls == 2


async def test_lifespan_handles_active_sync_lock_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "vault.db"
    settings = VaultSettings(db_path=db_path, auto_sync_hours=6.0)
    store = SQLiteVaultStore(db_path)
    mcp = create_mcp_server(settings)

    async def fake_sync_locked(self: object, force: bool = False) -> SyncSummary:
        raise SyncInProgressError("A repository sync is already in progress.")

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        lambda _fallback=None: "test-token",
    )
    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.SyncService.sync",
        fake_sync_locked,
    )

    lifespan = build_lifespan(store, settings)
    async with lifespan(mcp):
        await asyncio.sleep(0.05)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "sync already in progress" in captured.err


async def test_mcp_tool_errors_and_background_sync_error_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from github_vault_mcp.domain.exceptions import GitHubAuthError

    db_path = tmp_path / "vault.db"
    _seed_store(db_path)
    settings = VaultSettings(db_path=db_path, auto_sync_hours=6.0)
    store = SQLiteVaultStore(db_path)
    mcp = create_mcp_server(settings)

    missing_bp = _parse_tool_payload(
        await mcp.call_tool("get_project_blueprint", {"repo_name": "does-not-exist"})
    )
    assert "error" in missing_bp

    missing_file = _parse_tool_payload(
        await mcp.call_tool(
            "read_repository_file",
            {"repo_name": "karasu-eval", "file_path": "nope.py"},
        )
    )
    assert "error" in missing_file

    def raise_auth(_fallback: str | None = None) -> str:
        raise GitHubAuthError("no token configured")

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        raise_auth,
    )
    sync_err = _parse_tool_payload(
        await mcp.call_tool("sync_repositories", {"force": False})
    )
    assert sync_err == {"error": "no token configured"}

    # Background sync logs VaultError to stderr
    lifespan = build_lifespan(store, settings)
    async with lifespan(mcp):
        await asyncio.sleep(0.05)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Background sync failed: no token configured" in captured.err

    # Background sync logs unexpected Exception to stderr
    def raise_runtime(_fallback: str | None = None) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        raise_runtime,
    )
    async with lifespan(mcp):
        await asyncio.sleep(0.05)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Unexpected background sync error: boom" in captured.err

    # Lifespan cancels an in-flight background sync cleanly on shutdown
    async def slow_sync(self: object, force: bool = False) -> SyncSummary:
        await asyncio.sleep(10)
        return SyncSummary(
            synced_repos=0,
            skipped_repos=0,
            pruned_repos=0,
            indexed_files=0,
            duration_seconds=0.0,
        )

    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.resolve_github_token",
        lambda _fallback=None: "test-token",
    )
    monkeypatch.setattr(
        "github_vault_mcp.interfaces.mcp.server.SyncService.sync",
        slow_sync,
    )
    async with lifespan(mcp):
        await asyncio.sleep(0.01)

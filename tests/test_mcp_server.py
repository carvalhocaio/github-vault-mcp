import json
from pathlib import Path
from typing import Any

import pytest

from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.models import (
    IndexedFile,
    RepositoryMetadata,
    SyncSummary,
)
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore
from github_vault_mcp.interfaces.mcp.server import create_mcp_server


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

import base64
import subprocess
from pathlib import Path

import httpx
import pytest

from github_vault_mcp.application.sync_service import SyncService
from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.exceptions import GitHubAuthError
from github_vault_mcp.infrastructure.github_client import (
    GitHubClient,
    resolve_github_token,
)
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def test_resolve_github_token_prefers_gh_cli_then_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run_ok(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["gh"], returncode=0, stdout="gh-tok\n")

    monkeypatch.setattr(subprocess, "run", fake_run_ok)
    monkeypatch.setenv("GITHUB_TOKEN", "env-tok")
    assert resolve_github_token() == "gh-tok"

    def fake_run_fail(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["gh"], returncode=1, stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run_fail)
    assert resolve_github_token() == "env-tok"

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(GitHubAuthError):
        resolve_github_token()


async def test_incremental_sync_skips_unchanged_and_updates_modified(
    tmp_path: Path,
) -> None:
    pushed_at_state = {"karasu-eval": "2026-11-20T10:00:00Z"}
    blob_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal blob_requests
        path = request.url.path

        if path == "/user/repos":
            return httpx.Response(
                200,
                json=[
                    {
                        "name": "karasu-eval",
                        "full_name": "carvalhocaio/karasu-eval",
                        "description": "Evaluation framework",
                        "topics": ["llm"],
                        "default_branch": "main",
                        "html_url": "https://github.com/carvalhocaio/karasu-eval",
                        "pushed_at": pushed_at_state["karasu-eval"],
                        "updated_at": pushed_at_state["karasu-eval"],
                        "private": True,
                        "fork": False,
                    },
                    {
                        "name": "forked-repo",
                        "full_name": "carvalhocaio/forked-repo",
                        "description": "Should be skipped",
                        "topics": [],
                        "default_branch": "main",
                        "html_url": "https://github.com/carvalhocaio/forked-repo",
                        "pushed_at": "2026-11-20T10:00:00Z",
                        "updated_at": "2026-11-20T10:00:00Z",
                        "private": False,
                        "fork": True,
                    },
                ],
            )

        if path == "/repos/carvalhocaio/karasu-eval/git/trees/main":
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {
                            "type": "blob",
                            "path": "README.md",
                            "sha": "sha-readme",
                            "size": 25,
                        },
                        {
                            "type": "blob",
                            "path": "uv.lock",
                            "sha": "sha-lock",
                            "size": 500,
                        },
                        {
                            "type": "blob",
                            "path": "src/huge.py",
                            "sha": "sha-huge",
                            "size": 200_000,
                        },
                    ]
                },
            )

        if path == "/repos/carvalhocaio/karasu-eval/git/blobs/sha-readme":
            blob_requests += 1
            return httpx.Response(
                200,
                json={"encoding": "base64", "content": _b64("# Karasu Eval\n")},
            )

        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=transport,
    ) as http_client:
        settings = VaultSettings(db_path=tmp_path / "vault.db")
        store = SQLiteVaultStore(settings.db_path)
        gh_client = GitHubClient(token="test-token", http_client=http_client)
        service = SyncService(github_client=gh_client, store=store, settings=settings)

        first = await service.sync(force=False)
        assert first.synced_repos == 1
        assert first.skipped_repos == 0
        assert first.indexed_files == 1
        assert blob_requests == 1

        second = await service.sync(force=False)
        assert second.synced_repos == 0
        assert second.skipped_repos == 1
        assert second.indexed_files == 0
        assert blob_requests == 1

        pushed_at_state["karasu-eval"] = "2026-11-21T12:00:00Z"
        third = await service.sync(force=False)
        assert third.synced_repos == 1
        assert third.skipped_repos == 0
        assert blob_requests == 2

        fourth = await service.sync(force=True)
        assert fourth.synced_repos == 1
        assert fourth.skipped_repos == 0
        assert blob_requests == 3

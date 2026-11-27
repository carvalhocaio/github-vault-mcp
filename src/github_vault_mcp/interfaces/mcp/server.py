import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from mcp.server.fastmcp import FastMCP

from github_vault_mcp.application.sync_service import SyncService
from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.exceptions import SyncInProgressError, VaultError
from github_vault_mcp.infrastructure.github_client import (
    GitHubClient,
    resolve_github_token,
)
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore


def _should_auto_sync(store: SQLiteVaultStore, settings: VaultSettings) -> bool:
    if settings.auto_sync_hours <= 0:
        return False
    last_sync = store.get_last_global_sync_at()
    if last_sync is None:
        return True
    elapsed_seconds = (datetime.now(UTC) - last_sync).total_seconds()
    return elapsed_seconds >= settings.auto_sync_hours * 3600


async def _run_background_sync(
    store: SQLiteVaultStore,
    settings: VaultSettings,
) -> None:
    try:
        token = await asyncio.to_thread(resolve_github_token, settings.github_token)
        github_client = GitHubClient(token=token)
        service = SyncService(
            github_client=github_client,
            store=store,
            settings=settings,
        )
        summary = await service.sync(force=False)
        print(
            "[github-vault-mcp] Background sync complete: "
            f"synced={summary.synced_repos}, "
            f"skipped={summary.skipped_repos}, "
            f"pruned={summary.pruned_repos}, "
            f"files={summary.indexed_files}, "
            f"duration={summary.duration_seconds}s",
            file=sys.stderr,
        )
    except SyncInProgressError:
        print(
            "[github-vault-mcp] Background sync skipped: sync already in progress.",
            file=sys.stderr,
        )
    except VaultError as exc:
        print(
            f"[github-vault-mcp] Background sync failed: {exc}",
            file=sys.stderr,
        )
    except Exception as exc:
        print(
            f"[github-vault-mcp] Unexpected background sync error: {exc}",
            file=sys.stderr,
        )


def build_lifespan(
    store: SQLiteVaultStore,
    settings: VaultSettings,
) -> Callable[[FastMCP[Any]], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(_server: FastMCP[Any]) -> AsyncIterator[None]:
        bg_task: asyncio.Task[None] | None = None
        if _should_auto_sync(store, settings):
            bg_task = asyncio.create_task(_run_background_sync(store, settings))
        try:
            yield
        finally:
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await bg_task

    return lifespan


def create_mcp_server(settings: VaultSettings | None = None) -> FastMCP:
    resolved_settings = settings or VaultSettings()
    store = SQLiteVaultStore(resolved_settings.db_path)
    mcp = FastMCP(
        "github-vault-mcp",
        lifespan=build_lifespan(store, resolved_settings),
    )

    @mcp.tool()
    async def search_my_repositories(
        query: str,
        repo_filter: str | None = None,
        file_extension: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Search the user's personal GitHub repositories indexed in the local vault.

        ALWAYS call this tool during architectural planning (plan-mode) whenever
        designing a feature, choosing a library, setting up project tooling, or
        solving a domain problem (for example: LLM evaluation, agents, CI gates,
        templates, MCP servers, or data pipelines) to check how the user already
        solved or structured similar problems in their own GitHub repositories,
        complementing external documentation such as Context7.

        Args:
            query: Search terms (e.g. "karasu-eval", "ruff pyright makefile",
                "fastapi sqlite").
            repo_filter: Optional exact repository name to restrict the search.
            file_extension: Optional file extension filter (e.g. ".py", ".md",
                "toml").
            limit: Maximum number of ranked matches to return (default 8, max 50).
        """
        results = store.search(
            query=query,
            repo_filter=repo_filter,
            file_extension=file_extension,
            limit=limit,
        )
        return {
            "query": query,
            "count": len(results),
            "results": [item.model_dump() for item in results],
        }

    @mcp.tool()
    def get_project_blueprint(repo_name: str) -> dict[str, Any]:
        """Retrieve the architectural blueprint of an indexed GitHub repository.

        Call this tool right after finding a relevant repository via
        `search_my_repositories` to understand its overall architecture,
        dependencies, directory layout, README documentation, and build/tooling
        conventions before reading individual implementation files.

        Args:
            repo_name: Exact repository name (e.g. "karasu-eval", "python-template").
        """
        try:
            blueprint = store.get_blueprint(repo_name)
        except VaultError as exc:
            return {"error": str(exc)}
        return blueprint.model_dump()

    @mcp.tool()
    def read_repository_file(
        repo_name: str,
        file_path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> dict[str, Any]:
        """Read a specific line range from a file indexed in the local repository vault.

        Use this after `search_my_repositories` or `get_project_blueprint` to
        inspect exact implementation details without loading entire large files
        into the context window.

        Args:
            repo_name: Exact repository name.
            file_path: Relative file path inside the repository.
            start_line: 1-based inclusive start line (default 1).
            end_line: 1-based inclusive end line (default 200).
        """
        try:
            result = store.read_file_lines(
                repo_name=repo_name,
                file_path=file_path,
                start_line=start_line,
                end_line=end_line,
            )
        except VaultError as exc:
            return {"error": str(exc)}
        return result.model_dump()

    @mcp.tool()
    async def sync_repositories(force: bool = False) -> dict[str, Any]:
        """Synchronize the user's GitHub repositories into the local SQLite FTS5 vault.

        Uses incremental `pushed_at` comparison so unchanged repositories are
        skipped unless `force=True` is passed.

        Args:
            force: When True, re-indexes all repositories even if `pushed_at`
                matches the local database.
        """
        try:
            token = resolve_github_token(resolved_settings.github_token)
            github_client = GitHubClient(token=token)
            service = SyncService(
                github_client=github_client,
                store=store,
                settings=resolved_settings,
            )
            summary = await service.sync(force=force)
        except VaultError as exc:
            return {"error": str(exc)}
        return summary.model_dump()

    @mcp.prompt()
    def plan_with_personal_vault(task_description: str) -> str:
        """Guide an AI coding agent to plan a task using the user's GitHub vault."""
        return (
            "You are planning an engineering task for the user.\n"
            f"Task: {task_description}\n\n"
            "Follow this planning workflow:\n"
            "1. Query `search_my_repositories` with relevant domain, library, and "
            "tooling keywords to find related past implementations in the user's "
            "personal GitHub repositories.\n"
            "2. Call `get_project_blueprint` on the top matching repository (and "
            "`read_repository_file` for specific patterns) to inspect architecture, "
            "dependencies, Makefile/CI conventions, and code style.\n"
            "3. Cross-reference external documentation (such as Context7 or web "
            "docs) if up-to-date library APIs are needed.\n"
            "4. Synthesize an architectural plan that aligns with the user's "
            "established conventions and avoids reinventing existing patterns."
        )

    return mcp

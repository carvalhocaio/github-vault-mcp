import time
from collections.abc import Callable

from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.exceptions import SyncInProgressError
from github_vault_mcp.domain.filters import should_index_file
from github_vault_mcp.domain.models import SyncSummary
from github_vault_mcp.infrastructure.github_client import GitHubClient
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore


class SyncService:
    def __init__(
        self,
        github_client: GitHubClient,
        store: SQLiteVaultStore,
        settings: VaultSettings,
    ) -> None:
        self._github = github_client
        self._store = store
        self._settings = settings

    async def sync(
        self,
        force: bool = False,
        progress_callback: Callable[[str], None] | None = None,
    ) -> SyncSummary:
        if not self._store.try_acquire_sync_lock():
            raise SyncInProgressError("A repository sync is already in progress.")

        started_at = time.monotonic()
        completed = False
        try:
            repos = await self._github.list_owned_repositories(
                include_forks=self._settings.include_forks
            )

            active_names = {repo.name for repo in repos}
            stored_names = set(self._store.list_repository_names())
            stale_names = sorted(stored_names - active_names)
            pruned_repos = self._store.delete_repositories(stale_names)
            if progress_callback is not None:
                for name in stale_names:
                    progress_callback(f"prune {name} (deleted on GitHub)")

            synced_repos = 0
            skipped_repos = 0
            indexed_files = 0

            for repo in repos:
                stored_pushed_at = self._store.get_repo_pushed_at(repo.name)
                if (
                    not force
                    and stored_pushed_at is not None
                    and stored_pushed_at == repo.pushed_at
                ):
                    skipped_repos += 1
                    if progress_callback is not None:
                        progress_callback(f"skip  {repo.full_name} (unchanged)")
                    continue

                tree_entries = await self._github.fetch_repository_tree(
                    repo.full_name, repo.default_branch
                )
                eligible_entries = [
                    entry
                    for entry in tree_entries
                    if should_index_file(
                        entry.path,
                        size_bytes=entry.size,
                        max_size_bytes=self._settings.max_file_size_bytes,
                    )
                ]

                files = await self._github.fetch_blob_contents(
                    repo_name=repo.name,
                    full_name=repo.full_name,
                    entries=eligible_entries,
                    max_concurrency=self._settings.max_concurrency,
                    max_size_bytes=self._settings.max_file_size_bytes,
                )
                self._store.replace_repository_files(repo, files)
                synced_repos += 1
                indexed_files += len(files)

                if progress_callback is not None:
                    progress_callback(
                        f"sync  {repo.full_name} ({len(files)} files indexed)"
                    )

            duration_seconds = round(time.monotonic() - started_at, 3)
            completed = True
            return SyncSummary(
                synced_repos=synced_repos,
                skipped_repos=skipped_repos,
                pruned_repos=pruned_repos,
                indexed_files=indexed_files,
                duration_seconds=duration_seconds,
            )
        finally:
            self._store.release_sync_lock(completed=completed)

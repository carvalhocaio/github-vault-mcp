import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from github_vault_mcp.domain.exceptions import (
    FileNotFoundInVaultError,
    RepositoryNotFoundError,
)
from github_vault_mcp.domain.models import IndexedFile, RepositoryMetadata
from github_vault_mcp.infrastructure.sqlite_store import (
    SQLiteVaultStore,
    sanitize_fts_query,
)


def _sample_repo(
    name: str,
    description: str = "",
    topics: list[str] | None = None,
    pushed_at: str = "2026-11-20T10:00:00Z",
) -> RepositoryMetadata:
    return RepositoryMetadata(
        name=name,
        full_name=f"carvalhocaio/{name}",
        description=description,
        topics=topics or [],
        default_branch="main",
        html_url=f"https://github.com/carvalhocaio/{name}",
        pushed_at=pushed_at,
        updated_at=pushed_at,
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("karasu-eval", '"karasu-eval"'),
        ("foo/bar.py:10", '"foo/bar.py:10"'),
        ("AND OR NOT (test)", '"AND" "OR" "NOT" "(test)"'),
        ('quote "here"', '"quote" """here"""'),
        ("   ", ""),
    ],
)
def test_sanitize_fts_query(raw: str, expected: str) -> None:
    assert sanitize_fts_query(raw) == expected


def test_bm25_ranks_repo_name_and_readme_above_body_matches(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")

    store.replace_repository_files(
        _sample_repo(
            name="other-repo",
            description="Generic utilities",
        ),
        [
            IndexedFile(
                repo_name="other-repo",
                file_path="src/notes.py",
                sha="sha1",
                size_bytes=50,
                content="# mentions evaluation once in body",
            )
        ],
    )
    store.replace_repository_files(
        _sample_repo(
            name="karasu-eval",
            description="LLM evaluation harness",
            topics=["llm", "evaluation"],
        ),
        [
            IndexedFile(
                repo_name="karasu-eval",
                file_path="README.md",
                sha="sha2",
                size_bytes=100,
                content="# karasu-eval\nLLM evaluation harness with rubric gates.",
            )
        ],
    )

    results = store.search("evaluation")
    assert len(results) == 2
    assert results[0].repo_name == "karasu-eval"
    assert results[0].file_path == "README.md"

    hyphen_results = store.search("karasu-eval")
    assert len(hyphen_results) == 1
    assert hyphen_results[0].repo_name == "karasu-eval"


def test_search_filters_by_repo_and_extension(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")
    store.replace_repository_files(
        _sample_repo(name="alpha"),
        [
            IndexedFile(
                repo_name="alpha",
                file_path="README.md",
                sha="s1",
                size_bytes=20,
                content="pydantic settings",
            ),
            IndexedFile(
                repo_name="alpha",
                file_path="src/config.py",
                sha="s2",
                size_bytes=20,
                content="pydantic settings",
            ),
        ],
    )
    store.replace_repository_files(
        _sample_repo(name="beta"),
        [
            IndexedFile(
                repo_name="beta",
                file_path="src/config.py",
                sha="s3",
                size_bytes=20,
                content="pydantic settings",
            )
        ],
    )

    filtered = store.search("pydantic", repo_filter="alpha", file_extension=".py")
    assert len(filtered) == 1
    assert filtered[0].repo_name == "alpha"
    assert filtered[0].file_path == "src/config.py"


def test_get_blueprint_and_read_file_lines(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")
    store.replace_repository_files(
        _sample_repo(name="python-template", description="Starter template"),
        [
            IndexedFile(
                repo_name="python-template",
                file_path="README.md",
                sha="s1",
                size_bytes=15,
                content="# Template",
            ),
            IndexedFile(
                repo_name="python-template",
                file_path="pyproject.toml",
                sha="s2",
                size_bytes=30,
                content="[project]\nname = 'template'\n",
            ),
            IndexedFile(
                repo_name="python-template",
                file_path="src/app.py",
                sha="s3",
                size_bytes=30,
                content="line1\nline2\nline3\nline4",
            ),
        ],
    )

    blueprint = store.get_blueprint("python-template")
    assert blueprint.repository.name == "python-template"
    assert blueprint.readme_content == "# Template"
    assert "pyproject.toml" in blueprint.manifests
    assert blueprint.file_tree == ["README.md", "pyproject.toml", "src/app.py"]

    lines = store.read_file_lines(
        "python-template", "src/app.py", start_line=2, end_line=3
    )
    assert lines.content == "line2\nline3"
    assert lines.total_lines == 4

    with pytest.raises(RepositoryNotFoundError):
        store.get_blueprint("missing-repo")

    with pytest.raises(FileNotFoundInVaultError):
        store.read_file_lines("python-template", "missing.py")


def test_delete_repositories_prunes_repos_files_and_fts(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")
    store.replace_repository_files(
        _sample_repo(name="keep-repo", description="Keep this"),
        [
            IndexedFile(
                repo_name="keep-repo",
                file_path="README.md",
                sha="s1",
                size_bytes=20,
                content="sharedkeyword keep",
            )
        ],
    )
    store.replace_repository_files(
        _sample_repo(name="stale-repo", description="Delete this"),
        [
            IndexedFile(
                repo_name="stale-repo",
                file_path="README.md",
                sha="s2",
                size_bytes=20,
                content="sharedkeyword staleonly",
            )
        ],
    )

    deleted = store.delete_repositories(["stale-repo", "nonexistent"])
    assert deleted == 1
    assert store.list_repository_names() == ["keep-repo"]

    with pytest.raises(RepositoryNotFoundError):
        store.get_blueprint("stale-repo")

    assert store.search("staleonly") == []
    results = store.search("sharedkeyword")
    assert [r.repo_name for r in results] == ["keep-repo"]


def test_sync_lock_concurrency_and_stale_timeout(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")

    assert store.get_last_global_sync_at() is None
    assert store.try_acquire_sync_lock() is True
    assert store.is_sync_in_progress() is True
    # Second concurrent caller is blocked while lock is active
    assert store.try_acquire_sync_lock() is False

    # Releasing without completion keeps last_global_sync_at unset
    store.release_sync_lock(completed=False)
    assert store.is_sync_in_progress() is False
    assert store.get_last_global_sync_at() is None

    # Re-acquire and release with completion updates last_global_sync_at
    assert store.try_acquire_sync_lock() is True
    store.release_sync_lock(completed=True)
    last_sync = store.get_last_global_sync_at()
    assert last_sync is not None

    # Simulate a stale lock older than timeout
    stale_ts = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()
    with store._connect() as conn:
        store._set_metadata(conn, "sync_in_progress", "1")
        store._set_metadata(conn, "sync_started_at", stale_ts)

    assert store.is_sync_in_progress(stale_after_seconds=900) is False
    assert store.try_acquire_sync_lock(stale_after_seconds=900) is True
    store.release_sync_lock(completed=False)


def test_sqlite_uses_wal_and_busy_timeout(tmp_path: Path) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")
    with store._connect() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
    assert str(journal_mode).lower() == "wal"
    assert int(busy_timeout) == 5000


def test_store_edge_cases_and_error_rollbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = SQLiteVaultStore(tmp_path / "vault.db")

    # Empty search query
    assert store.search("   ") == []

    # _parse_iso_utc invalid & naive timestamps
    assert store._parse_iso_utc("not-a-timestamp") is None
    assert store._parse_iso_utc("2026-11-27T10:00:00") == datetime(
        2026, 11, 27, 10, 0, tzinfo=UTC
    )

    # is_sync_in_progress with missing sync_started_at
    with store._connect() as conn:
        store._set_metadata(conn, "sync_in_progress", "1")
    assert store.is_sync_in_progress() is False

    # Manifest truncation in get_blueprint
    store.replace_repository_files(
        _sample_repo(name="big-manifest"),
        [
            IndexedFile(
                repo_name="big-manifest",
                file_path="pyproject.toml",
                sha="s1",
                size_bytes=50,
                content="a" * 50,
            )
        ],
    )
    bp = store.get_blueprint("big-manifest", max_manifest_chars=10)
    assert bp.manifests["pyproject.toml"] == "aaaaaaaaaa\n... [truncated]"

    # Rollback paths in try_acquire_sync_lock and release_sync_lock
    def fail_set(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("simulated failure")

    monkeypatch.setattr(store, "_set_metadata", fail_set)
    with pytest.raises(sqlite3.OperationalError):
        store.try_acquire_sync_lock()
    with pytest.raises(sqlite3.OperationalError):
        store.release_sync_lock()

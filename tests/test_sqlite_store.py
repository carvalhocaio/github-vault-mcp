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

import pytest

from github_vault_mcp.domain.filters import (
    DEFAULT_MAX_FILE_SIZE_BYTES,
    should_index_file,
)


@pytest.mark.parametrize(
    "path",
    [
        "src/app/main.py",
        "web/Button.tsx",
        "web/index.ts",
        "scripts/build.js",
        "cmd/server/main.go",
        "src/lib.rs",
        "README.md",
        "pyproject.toml",
        ".github/workflows/ci.yml",
        "docker-compose.yaml",
        "package.json",
        "migrations/001.sql",
        "scripts/deploy.sh",
        "Makefile",
        "docker/Dockerfile",
    ],
)
def test_should_index_allowed_files(path: str) -> None:
    assert should_index_file(path, size_bytes=1024) is True


@pytest.mark.parametrize(
    "path",
    [
        "uv.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        ".gitignore",
        ".DS_Store",
        ".git/config",
        ".venv/lib/site.py",
        "venv/bin/activate.sh",
        "frontend/node_modules/pkg/index.js",
        "src/__pycache__/main.py",
        "dist/bundle.js",
        "build/output.py",
        ".pytest_cache/README.md",
        ".ruff_cache/0.1.0/cache.json",
        "assets/logo.png",
        "archive.zip",
    ],
)
def test_should_exclude_noise_and_lockfiles(path: str) -> None:
    assert should_index_file(path, size_bytes=512) is False


def test_should_respect_max_file_size() -> None:
    assert should_index_file("") is False
    assert should_index_file("src/small.py", size_bytes=DEFAULT_MAX_FILE_SIZE_BYTES)
    assert (
        should_index_file("src/large.py", size_bytes=DEFAULT_MAX_FILE_SIZE_BYTES + 1)
        is False
    )

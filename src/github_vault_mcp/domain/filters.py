from pathlib import PurePosixPath

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".go",
        ".rs",
        ".md",
        ".toml",
        ".yaml",
        ".yml",
        ".json",
        ".sql",
        ".sh",
    }
)

ALLOWED_FILENAMES: frozenset[str] = frozenset({"Makefile", "Dockerfile"})

EXCLUDED_FILENAMES: frozenset[str] = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        ".gitignore",
        ".DS_Store",
    }
)

EXCLUDED_DIR_PARTS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        ".pytest_cache",
        ".ruff_cache",
    }
)

DEFAULT_MAX_FILE_SIZE_BYTES = 150 * 1024


def should_index_file(
    file_path: str,
    size_bytes: int | None = None,
    max_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
) -> bool:
    if not file_path:
        return False

    if size_bytes is not None and size_bytes > max_size_bytes:
        return False

    posix_path = PurePosixPath(file_path)
    parts = posix_path.parts
    if any(part in EXCLUDED_DIR_PARTS for part in parts[:-1]):
        return False

    filename = posix_path.name
    if filename in EXCLUDED_FILENAMES:
        return False

    if filename in ALLOWED_FILENAMES:
        return True

    return posix_path.suffix.lower() in ALLOWED_EXTENSIONS

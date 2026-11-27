import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from github_vault_mcp.domain.exceptions import (
    FileNotFoundInVaultError,
    RepositoryNotFoundError,
)
from github_vault_mcp.domain.models import (
    FileLinesResult,
    IndexedFile,
    ProjectBlueprint,
    RepositoryMetadata,
    SearchResult,
)

KEY_MANIFEST_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "package.json",
    "Makefile",
    "go.mod",
    "Cargo.toml",
    "Dockerfile",
)


def sanitize_fts_query(query: str) -> str:
    tokens = [part.strip() for part in query.split() if part.strip()]
    if not tokens:
        return ""
    quoted = [f'"{token.replace('"', '""')}"' for token in tokens]
    return " ".join(quoted)


class SQLiteVaultStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path.expanduser()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS repositories (
                    name TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    topics_json TEXT NOT NULL DEFAULT '[]',
                    default_branch TEXT NOT NULL DEFAULT 'main',
                    html_url TEXT NOT NULL,
                    pushed_at TEXT,
                    updated_at TEXT,
                    is_private INTEGER NOT NULL DEFAULT 0,
                    is_fork INTEGER NOT NULL DEFAULT 0,
                    last_synced_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo_name TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    sha TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    UNIQUE(repo_name, file_path)
                );

                CREATE INDEX IF NOT EXISTS idx_files_repo_name
                    ON files(repo_name);

                CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
                    repo_name,
                    repo_description,
                    repo_topics,
                    file_path,
                    content,
                    tokenize='unicode61'
                );
                """
            )

    def get_repo_pushed_at(self, repo_name: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT pushed_at FROM repositories WHERE name = ?",
                (repo_name,),
            ).fetchone()
            return row["pushed_at"] if row is not None else None

    def replace_repository_files(
        self,
        repo: RepositoryMetadata,
        files: list[IndexedFile],
    ) -> None:
        now_iso = datetime.now(UTC).isoformat()
        topics_text = " ".join(repo.topics)
        topics_json = json.dumps(repo.topics)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO repositories (
                    name, full_name, description, topics_json, default_branch,
                    html_url, pushed_at, updated_at, is_private, is_fork, last_synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    full_name = excluded.full_name,
                    description = excluded.description,
                    topics_json = excluded.topics_json,
                    default_branch = excluded.default_branch,
                    html_url = excluded.html_url,
                    pushed_at = excluded.pushed_at,
                    updated_at = excluded.updated_at,
                    is_private = excluded.is_private,
                    is_fork = excluded.is_fork,
                    last_synced_at = excluded.last_synced_at
                """,
                (
                    repo.name,
                    repo.full_name,
                    repo.description,
                    topics_json,
                    repo.default_branch,
                    repo.html_url,
                    repo.pushed_at,
                    repo.updated_at,
                    int(repo.is_private),
                    int(repo.is_fork),
                    now_iso,
                ),
            )
            conn.execute("DELETE FROM files WHERE repo_name = ?", (repo.name,))
            conn.execute("DELETE FROM files_fts WHERE repo_name = ?", (repo.name,))

            if files:
                conn.executemany(
                    """
                    INSERT INTO files (repo_name, file_path, sha, size_bytes, content)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (f.repo_name, f.file_path, f.sha, f.size_bytes, f.content)
                        for f in files
                    ],
                )
                conn.executemany(
                    """
                    INSERT INTO files_fts (
                        repo_name, repo_description, repo_topics, file_path, content
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            repo.name,
                            repo.description,
                            topics_text,
                            f.file_path,
                            f.content,
                        )
                        for f in files
                    ],
                )

    def search(
        self,
        query: str,
        repo_filter: str | None = None,
        file_extension: str | None = None,
        limit: int = 8,
    ) -> list[SearchResult]:
        fts_query = sanitize_fts_query(query)
        if not fts_query:
            return []

        clauses = ["files_fts MATCH ?"]
        params: list[object] = [fts_query]

        if repo_filter:
            clauses.append("files_fts.repo_name = ?")
            params.append(repo_filter)

        if file_extension:
            ext = (
                file_extension
                if file_extension.startswith(".")
                else f".{file_extension}"
            )
            clauses.append("files_fts.file_path LIKE ?")
            params.append(f"%{ext}")

        where_sql = " AND ".join(clauses)
        safe_limit = max(1, min(limit, 50))
        params.append(safe_limit)

        sql = f"""
            SELECT
                repo_name,
                repo_description,
                file_path,
                bm25(files_fts, 10.0, 5.0, 5.0, 8.0, 1.0) AS raw_score,
                snippet(files_fts, 4, '>>>', '<<<', '...', 24) AS snippet
            FROM files_fts
            WHERE {where_sql}
            ORDER BY raw_score ASC
            LIMIT ?
        """

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            SearchResult(
                repo_name=row["repo_name"],
                repo_description=row["repo_description"],
                file_path=row["file_path"],
                relevance_score=round(-float(row["raw_score"]), 4),
                snippet=row["snippet"] or "",
            )
            for row in rows
        ]

    def get_blueprint(
        self,
        repo_name: str,
        max_manifest_chars: int = 8000,
    ) -> ProjectBlueprint:
        with self._connect() as conn:
            repo_row = conn.execute(
                "SELECT * FROM repositories WHERE name = ?",
                (repo_name,),
            ).fetchone()
            if repo_row is None:
                raise RepositoryNotFoundError(
                    f"Repository '{repo_name}' is not indexed in the local vault."
                )

            file_rows = conn.execute(
                """
                SELECT file_path, content
                FROM files
                WHERE repo_name = ?
                ORDER BY file_path ASC
                """,
                (repo_name,),
            ).fetchall()

        repo_meta = RepositoryMetadata(
            name=repo_row["name"],
            full_name=repo_row["full_name"],
            description=repo_row["description"],
            topics=json.loads(repo_row["topics_json"]),
            default_branch=repo_row["default_branch"],
            html_url=repo_row["html_url"],
            pushed_at=repo_row["pushed_at"],
            updated_at=repo_row["updated_at"],
            is_private=bool(repo_row["is_private"]),
            is_fork=bool(repo_row["is_fork"]),
        )

        file_tree = [row["file_path"] for row in file_rows]
        content_by_path = {row["file_path"]: row["content"] for row in file_rows}

        readme_content: str | None = None
        for path, content in content_by_path.items():
            if path.lower() == "readme.md":
                readme_content = content
                break

        manifests: dict[str, str] = {}
        for manifest_name in KEY_MANIFEST_FILES:
            if manifest_name in content_by_path:
                text = content_by_path[manifest_name]
                if len(text) > max_manifest_chars:
                    text = text[:max_manifest_chars] + "\n... [truncated]"
                manifests[manifest_name] = text

        return ProjectBlueprint(
            repository=repo_meta,
            file_tree=file_tree,
            readme_content=readme_content,
            manifests=manifests,
        )

    def read_file_lines(
        self,
        repo_name: str,
        file_path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> FileLinesResult:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT content
                FROM files
                WHERE repo_name = ? AND file_path = ?
                """,
                (repo_name, file_path),
            ).fetchone()

        if row is None:
            raise FileNotFoundInVaultError(
                f"File '{file_path}' not found in repository '{repo_name}'."
            )

        lines = row["content"].splitlines()
        total_lines = len(lines)
        safe_start = max(1, start_line)
        safe_end = max(safe_start, end_line)
        selected = lines[safe_start - 1 : safe_end]

        return FileLinesResult(
            repo_name=repo_name,
            file_path=file_path,
            start_line=safe_start,
            end_line=min(safe_end, total_lines),
            total_lines=total_lines,
            content="\n".join(selected),
        )

from pydantic import BaseModel, Field


class RepositoryMetadata(BaseModel):
    name: str
    full_name: str
    description: str = ""
    topics: list[str] = Field(default_factory=list)
    default_branch: str = "main"
    html_url: str
    pushed_at: str | None = None
    updated_at: str | None = None
    is_private: bool = False
    is_fork: bool = False


class GitTreeEntry(BaseModel):
    path: str
    sha: str
    size: int | None = None


class IndexedFile(BaseModel):
    repo_name: str
    file_path: str
    sha: str
    size_bytes: int
    content: str


class SearchResult(BaseModel):
    repo_name: str
    repo_description: str
    file_path: str
    relevance_score: float
    snippet: str


class ProjectBlueprint(BaseModel):
    repository: RepositoryMetadata
    file_tree: list[str]
    readme_content: str | None = None
    manifests: dict[str, str] = Field(default_factory=dict)


class FileLinesResult(BaseModel):
    repo_name: str
    file_path: str
    start_line: int
    end_line: int
    total_lines: int
    content: str


class SyncSummary(BaseModel):
    synced_repos: int
    skipped_repos: int
    pruned_repos: int = 0
    indexed_files: int
    duration_seconds: float

import asyncio
import base64
import os
import re
import subprocess

import httpx

from github_vault_mcp.domain.exceptions import GitHubAPIError, GitHubAuthError
from github_vault_mcp.domain.models import GitTreeEntry, IndexedFile, RepositoryMetadata

_NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


def resolve_github_token(fallback_token: str | None = None) -> str:
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if result.returncode == 0:
            token = result.stdout.strip()
            if token:
                return token
    except (OSError, subprocess.SubprocessError):
        pass

    env_token = fallback_token or os.environ.get("GITHUB_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    raise GitHubAuthError(
        "GitHub token not found. Run `gh auth login` or set GITHUB_TOKEN."
    )


def _parse_next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    match = _NEXT_LINK_RE.search(link_header)
    return match.group(1) if match else None


class GitHubClient:
    def __init__(
        self,
        token: str,
        base_url: str = "https://api.github.com",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._external_client = http_client

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )

    async def list_owned_repositories(
        self,
        include_forks: bool = False,
    ) -> list[RepositoryMetadata]:
        if self._external_client is not None:
            return await self._list_owned_repositories(
                self._external_client, include_forks
            )
        async with self._build_client() as client:
            return await self._list_owned_repositories(client, include_forks)

    async def _list_owned_repositories(
        self,
        client: httpx.AsyncClient,
        include_forks: bool,
    ) -> list[RepositoryMetadata]:
        repos: list[RepositoryMetadata] = []
        next_url: str | None = "/user/repos?affiliation=owner&per_page=100"

        while next_url is not None:
            response = await client.get(next_url)
            if response.status_code >= 400:
                raise GitHubAPIError(
                    f"Failed to list repositories ({response.status_code}): "
                    f"{response.text}"
                )

            payload = response.json()
            for item in payload:
                is_fork = bool(item.get("fork", False))
                if is_fork and not include_forks:
                    continue
                repos.append(
                    RepositoryMetadata(
                        name=item["name"],
                        full_name=item["full_name"],
                        description=item.get("description") or "",
                        topics=list(item.get("topics") or []),
                        default_branch=item.get("default_branch") or "main",
                        html_url=item["html_url"],
                        pushed_at=item.get("pushed_at"),
                        updated_at=item.get("updated_at"),
                        is_private=bool(item.get("private", False)),
                        is_fork=is_fork,
                    )
                )

            next_url = _parse_next_link(response.headers.get("Link"))

        return repos

    async def fetch_repository_tree(
        self,
        full_name: str,
        default_branch: str,
    ) -> list[GitTreeEntry]:
        if self._external_client is not None:
            return await self._fetch_repository_tree(
                self._external_client, full_name, default_branch
            )
        async with self._build_client() as client:
            return await self._fetch_repository_tree(client, full_name, default_branch)

    async def _fetch_repository_tree(
        self,
        client: httpx.AsyncClient,
        full_name: str,
        default_branch: str,
    ) -> list[GitTreeEntry]:
        url = f"/repos/{full_name}/git/trees/{default_branch}?recursive=1"
        response = await client.get(url)
        if response.status_code in (404, 409):
            return []
        if response.status_code >= 400:
            raise GitHubAPIError(
                f"Failed to fetch tree for {full_name} ({response.status_code}): "
                f"{response.text}"
            )

        data = response.json()
        entries: list[GitTreeEntry] = []
        for item in data.get("tree", []):
            if item.get("type") != "blob":
                continue
            entries.append(
                GitTreeEntry(
                    path=item["path"],
                    sha=item["sha"],
                    size=item.get("size"),
                )
            )
        return entries

    async def fetch_blob_contents(
        self,
        repo_name: str,
        full_name: str,
        entries: list[GitTreeEntry],
        max_concurrency: int = 10,
        max_size_bytes: int = 150 * 1024,
    ) -> list[IndexedFile]:
        if not entries:
            return []

        semaphore = asyncio.Semaphore(max_concurrency)
        if self._external_client is not None:
            tasks = [
                self._fetch_single_blob(
                    self._external_client,
                    semaphore,
                    repo_name,
                    full_name,
                    entry,
                    max_size_bytes,
                )
                for entry in entries
            ]
            results = await asyncio.gather(*tasks)
            return [item for item in results if item is not None]

        async with self._build_client() as client:
            tasks = [
                self._fetch_single_blob(
                    client,
                    semaphore,
                    repo_name,
                    full_name,
                    entry,
                    max_size_bytes,
                )
                for entry in entries
            ]
            results = await asyncio.gather(*tasks)
            return [item for item in results if item is not None]

    async def _fetch_single_blob(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        repo_name: str,
        full_name: str,
        entry: GitTreeEntry,
        max_size_bytes: int,
    ) -> IndexedFile | None:
        async with semaphore:
            response = await client.get(f"/repos/{full_name}/git/blobs/{entry.sha}")
            if response.status_code == 404:
                return None
            if response.status_code >= 400:
                raise GitHubAPIError(
                    f"Failed to fetch blob {entry.path} in {full_name} "
                    f"({response.status_code})"
                )

            payload = response.json()
            encoded = payload.get("content", "")
            encoding = payload.get("encoding", "base64")
            if encoding == "base64":
                raw_bytes = base64.b64decode(encoded)
            else:
                raw_bytes = encoded.encode("utf-8")

            if len(raw_bytes) > max_size_bytes:
                return None

            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return None

            return IndexedFile(
                repo_name=repo_name,
                file_path=entry.path,
                sha=entry.sha,
                size_bytes=len(raw_bytes),
                content=text,
            )

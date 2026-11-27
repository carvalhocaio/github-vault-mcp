import base64
import subprocess

import httpx
import pytest

from github_vault_mcp.domain.exceptions import GitHubAPIError
from github_vault_mcp.domain.models import GitTreeEntry
from github_vault_mcp.infrastructure.github_client import (
    GitHubClient,
    _parse_next_link,
    resolve_github_token,
)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def test_resolve_github_token_handles_subprocess_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_oserror(*args: object, **kwargs: object) -> object:
        raise OSError("gh not found")

    monkeypatch.setattr(subprocess, "run", raise_oserror)
    monkeypatch.setenv("GITHUB_TOKEN", "fallback-tok")
    assert resolve_github_token() == "fallback-tok"


def test_parse_next_link() -> None:
    assert _parse_next_link(None) is None
    assert (
        _parse_next_link('<https://api.github.com/user/repos?page=2>; rel="prev"')
        is None
    )
    assert (
        _parse_next_link(
            '<https://api.github.com/user/repos?page=2>; rel="next", '
            '<https://api.github.com/user/repos?page=5>; rel="last"'
        )
        == "https://api.github.com/user/repos?page=2"
    )


async def test_list_owned_repositories_pagination_and_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/repos" and request.url.params.get("page") != "2":
            return httpx.Response(
                200,
                headers={
                    "Link": (
                        "<https://api.github.com/user/repos"
                        '?affiliation=owner&per_page=100&page=2>; rel="next"'
                    )
                },
                json=[
                    {
                        "name": "repo-1",
                        "full_name": "u/repo-1",
                        "html_url": "https://github.com/u/repo-1",
                    }
                ],
            )
        if request.url.path == "/user/repos" and request.url.params.get("page") == "2":
            return httpx.Response(
                200,
                json=[
                    {
                        "name": "repo-2",
                        "full_name": "u/repo-2",
                        "html_url": "https://github.com/u/repo-2",
                    }
                ],
            )
        return httpx.Response(500, text="server error")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        base_url="https://api.github.com", transport=transport
    ) as http_client:
        client = GitHubClient(token="tok", http_client=http_client)
        repos = await client.list_owned_repositories()
        assert [r.name for r in repos] == ["repo-1", "repo-2"]

    def err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(err_handler),
    ) as http_client:
        client = GitHubClient(token="tok", http_client=http_client)
        with pytest.raises(GitHubAPIError, match="403"):
            await client.list_owned_repositories()


async def test_fetch_repository_tree_edge_cases() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "empty-repo" in request.url.path:
            return httpx.Response(409, text="Git Repository is empty.")
        if "missing-repo" in request.url.path:
            return httpx.Response(404, text="Not Found")
        if "broken-repo" in request.url.path:
            return httpx.Response(502, text="Bad Gateway")
        return httpx.Response(
            200,
            json={
                "tree": [
                    {"type": "tree", "path": "src", "sha": "t1"},
                    {"type": "blob", "path": "README.md", "sha": "b1", "size": 10},
                ]
            },
        )

    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        client = GitHubClient(token="tok", http_client=http_client)
        assert await client.fetch_repository_tree("u/empty-repo", "main") == []
        assert await client.fetch_repository_tree("u/missing-repo", "main") == []
        with pytest.raises(GitHubAPIError, match="502"):
            await client.fetch_repository_tree("u/broken-repo", "main")
        entries = await client.fetch_repository_tree("u/ok-repo", "main")
        assert [e.path for e in entries] == ["README.md"]


async def test_fetch_blob_contents_edge_cases() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        sha = request.url.path.rsplit("/", 1)[-1]
        if sha == "sha-404":
            return httpx.Response(404)
        if sha == "sha-500":
            return httpx.Response(500)
        if sha == "sha-utf8":
            return httpx.Response(
                200, json={"encoding": "utf-8", "content": "plain text"}
            )
        if sha == "sha-large":
            return httpx.Response(
                200, json={"encoding": "base64", "content": _b64("x" * 200)}
            )
        if sha == "sha-binary":
            raw = base64.b64encode(b"\xff\xfe\x00\x80").decode("ascii")
            return httpx.Response(200, json={"encoding": "base64", "content": raw})
        return httpx.Response(
            200, json={"encoding": "base64", "content": _b64("valid")}
        )

    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        client = GitHubClient(token="tok", http_client=http_client)

        assert await client.fetch_blob_contents("r", "u/r", []) == []

        files = await client.fetch_blob_contents(
            "r",
            "u/r",
            [
                GitTreeEntry(path="missing.py", sha="sha-404"),
                GitTreeEntry(path="plain.txt", sha="sha-utf8"),
                GitTreeEntry(path="large.py", sha="sha-large"),
                GitTreeEntry(path="bin.dat", sha="sha-binary"),
                GitTreeEntry(path="ok.py", sha="sha-ok"),
            ],
            max_size_bytes=50,
        )
        assert [f.file_path for f in files] == ["plain.txt", "ok.py"]

        with pytest.raises(GitHubAPIError, match="500"):
            await client.fetch_blob_contents(
                "r", "u/r", [GitTreeEntry(path="err.py", sha="sha-500")]
            )


async def test_github_client_internal_build_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/repos":
            return httpx.Response(200, json=[])
        if "/git/trees/" in request.url.path:
            return httpx.Response(200, json={"tree": []})
        return httpx.Response(
            200, json={"encoding": "base64", "content": _b64("hello")}
        )

    client = GitHubClient(token="tok")
    built = client._build_client()
    assert built.headers["Authorization"] == "Bearer tok"
    await built.aclose()

    monkeypatch.setattr(
        client,
        "_build_client",
        lambda: httpx.AsyncClient(
            base_url="https://api.github.com",
            transport=httpx.MockTransport(handler),
        ),
    )
    assert await client.list_owned_repositories() == []
    assert await client.fetch_repository_tree("u/r", "main") == []
    blobs = await client.fetch_blob_contents(
        "r", "u/r", [GitTreeEntry(path="a.py", sha="s1")]
    )
    assert len(blobs) == 1

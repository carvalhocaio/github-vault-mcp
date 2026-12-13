import argparse
import asyncio
import sys
from importlib.metadata import PackageNotFoundError, version

from github_vault_mcp.application.sync_service import SyncService
from github_vault_mcp.config import VaultSettings
from github_vault_mcp.domain.exceptions import VaultError
from github_vault_mcp.infrastructure.github_client import (
    GitHubClient,
    resolve_github_token,
)
from github_vault_mcp.infrastructure.sqlite_store import SQLiteVaultStore
from github_vault_mcp.interfaces.mcp.server import create_mcp_server


def _get_version() -> str:
    try:
        return version("github-vault-mcp")
    except PackageNotFoundError:
        return "0.0.0+dev"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="github-vault-mcp",
        description="Local-first GitHub repository knowledge base MCP server.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {_get_version()}",
    )
    subparsers = parser.add_subparsers(dest="command")

    sync_parser = subparsers.add_parser(
        "sync",
        help="Index owned GitHub repositories into the local SQLite FTS5 vault.",
    )
    sync_parser.add_argument(
        "--force",
        action="store_true",
        help="Re-index all repositories even if pushed_at has not changed.",
    )
    return parser


async def _run_sync(force: bool) -> int:
    settings = VaultSettings()
    token = resolve_github_token(settings.github_token)
    store = SQLiteVaultStore(settings.db_path)
    github_client = GitHubClient(token=token)
    service = SyncService(
        github_client=github_client,
        store=store,
        settings=settings,
    )
    summary = await service.sync(
        force=force,
        progress_callback=lambda msg: print(msg, file=sys.stderr),
    )
    print(
        f"Sync complete: synced={summary.synced_repos}, "
        f"skipped={summary.skipped_repos}, "
        f"pruned={summary.pruned_repos}, "
        f"files={summary.indexed_files}, "
        f"duration={summary.duration_seconds}s"
    )
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "sync":
        try:
            exit_code = asyncio.run(_run_sync(force=bool(args.force)))
        except VaultError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        raise SystemExit(exit_code)

    server = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()

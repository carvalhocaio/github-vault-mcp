# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-13

### Added
- `-V` / `--version` CLI flag reporting the installed package version with unit tests.
- PEP 561 `py.typed` marker and PyPI package metadata (`license`, `license-files`, `authors`, `keywords`, `classifiers`, `project.urls`).
- GitHub Actions CI (`ci.yml`) across Python 3.12 and 3.13 with distribution smoke tests, plus PyPI Trusted Publishing (`release.yml`).
- `CONTRIBUTING.md`, `CHANGELOG.md`, and `make build` target.

### Changed
- Updated `README.md` with `uvx github-vault-mcp` / `uv tool install` / `pip install` quick-start instructions for external Open Source users.
- Automatically target the authenticated GitHub user via `/user/repos?affiliation=owner`, removing the unused `VAULT_GITHUB_USER` (`github_user`) field from `VaultSettings`.

## [1.0.0]

### Added
- Local-first MCP server (`stdio`) indexing owned GitHub repositories into SQLite FTS5 with BM25 column weighting.
- MCP tools `search_my_repositories`, `get_project_blueprint`, `read_repository_file`, and `sync_repositories`, plus `plan_with_personal_vault` prompt.
- Incremental `pushed_at` sync, automatic background sync with SQLite WAL lock, deleted-repository pruning, and strict noise filtering.
- CLI (`github-vault-mcp` and `github-vault-mcp sync [--force]`) with MIT license and 100% test coverage.

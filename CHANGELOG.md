# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-13

### Added
- Local-first MCP server (`stdio`) indexing owned GitHub repositories into SQLite FTS5 with BM25 column weighting.
- MCP tools `search_my_repositories`, `get_project_blueprint`, `read_repository_file`, and `sync_repositories`, plus `plan_with_personal_vault` prompt.
- Incremental `pushed_at` sync, automatic background sync with SQLite WAL lock, deleted-repository pruning, and strict noise filtering.
- CLI (`github-vault-mcp`, `github-vault-mcp --version`, and `github-vault-mcp sync [--force]`) with MIT license and full unit test suite.
- PEP 561 `py.typed` marker and PyPI package metadata (`license`, `authors`, `keywords`, `classifiers`, `project.urls`).
- GitHub Actions CI (`ci.yml`) and PyPI Trusted Publishing (`release.yml`) workflows, plus `CONTRIBUTING.md` and `make build`.

### Changed
- Updated `README.md` with `uvx github-vault-mcp` / `pip install` quick-start instructions for external Open Source users.
- Automatically target the authenticated GitHub user via `/user/repos?affiliation=owner` (removing unused `VAULT_GITHUB_USER` from `VaultSettings`).

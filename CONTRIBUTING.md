# Contributing to github-vault-mcp

Contributions are welcome! Whether it's a bug fix, documentation improvement, or a new feature, here's how to get started.

## Development Setup

Prerequisites:
- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)

```bash
git clone https://github.com/carvalhocaio/github-vault-mcp.git
cd github-vault-mcp
make sync
```

## Quality Checks

Before opening a pull request, make sure all checks and distribution builds pass:

```bash
make check    # ruff check, ruff format --check, pyright, and pytest
make audit    # pip-audit vulnerability check
make build    # build wheel and sdist into dist/
```

## Pull Request Guidelines

- Keep changes focused and include unit tests for any new or modified behavior.
- Follow existing layering (`domain/`, `infrastructure/`, `application/`, `interfaces/mcp/`).
- Avoid breaking the MCP tool schemas or `stdio` behavior without updating tests and `README.md`.

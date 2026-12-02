# AGENTS.md

Context file for AI coding agents working on this repository.

## Essential Commands

```bash
# Install dependencies (ALWAYS uv, NEVER pip)
make install          # uv sync

# Run MCP server locally
make dev              # uv run obsidian-mcp-server

# Testing
make test             # uv run pytest tests/
make coverage         # uv run pytest --cov=obsidian_mcp --cov-report=term-missing tests/

# Linting & formatting
make lint             # uv run ruff check . && uv run pyright .
make format           # uv run ruff check --fix . && uv run ruff format .

# Pre-commit hooks (ruff, pyright, pylint, bandit, actionlint, pip-audit + general checks)
make hooks            # uv run pre-commit install
make check            # uv run pre-commit run --all-files

```

### Package Management — CRITICAL

- **ONLY use `uv`**, NEVER `pip` or `uv pip install`
- Add dependencies: `uv add package`
- Add dev dependencies: `uv add --dev package`
- Run tools: `uv run tool`
- **FORBIDDEN**: `pip install`, `uv pip install`, `@latest` syntax

### Testing

- Framework: `pytest` with `anyio` for async tests (NOT asyncio)
- Single test: `uv run pytest tests/test_basic.py::TestClassName::test_name -v`
- Coverage: `uv run pytest tests/ --cov=obsidian_mcp`
- CI minimum coverage: **60%** (measured total is ~65%; the gap is headroom, not
  a claim that the optional `semantic/` RAG modules are covered — they are not)
- CI test matrix: Python 3.11/3.12/3.13 on Linux, plus 3.11 on macOS and Windows
- All async tests must use `anyio` fixtures, not `asyncio`

## Architecture

### Core Concept

MCP (Model Context Protocol) server built with **FastMCP** that exposes Obsidian vault operations as tools, resources, and prompts. Acts as a bridge between AI assistants (Claude Desktop, Cursor, Claude Code, Cline, etc.) and a user's Obsidian knowledge base.

### Key Principles

1. **Vault-Agnostic**: Auto-detects vault structure. User config lives in `{vault}/.agents/vault.yaml`, not here.
2. **Skills System**: AI personas loaded from the **user's vault** at `{vault}/.agents/skills/`. Each skill has `SKILL.md` with YAML frontmatter.
3. **Separation of Concerns**: Tool registration (`tools/*.py`) → Business logic (`tools/*_logic.py`) → Utilities (`utils/*.py`).
4. **Security Model**: Path validation via `.forbidden_paths` and vault config. All file ops go through `utils/security.py`.
5. **Semantic search is external**: the `obsidianrag` tool set delegates to an ObsidianRAG service over loopback HTTP. There is no in-process RAG stack and no optional `rag` extra.

### Module Organization

```
obsidian_mcp/
├── server.py              # FastMCP instance, module registration, transport config
├── config.py              # Pydantic Settings (env: OBSIDIAN_VAULT_PATH, LOG_LEVEL, etc.)
├── vault_config.py        # Loads optional .agents/vault.yaml from user's vault
├── constants.py           # Centralized magic numbers (SearchLimits, FolderSuggestion, etc.)
├── messages.py            # User-facing message templates
├── result.py              # Generic Result[T] type for consistent return values
├── tools/                 # MCP Tools organized by domain
│   ├── navigation.py      # Read, list, search notes
│   ├── navigation_logic.py
│   ├── creation.py        # Create, edit, delete, template usage
│   ├── creation_logic.py
│   ├── analysis.py        # Vault stats, tag sync, quality checks
│   ├── analysis_logic.py
│   ├── graph.py           # Backlinks, orphans, connection analysis
│   ├── graph_logic.py
│   ├── agents.py          # Skills loader (from user vault/.agents/skills/)
│   ├── agents_logic.py
│   ├── agents_generator.py # Skill generation, suggestion, and sync tools
│   ├── context.py         # Vault structure and metadata
│   ├── context_logic.py
│   ├── obsidianrag.py     # External ObsidianRAG delegation (rag.* tools)
│   ├── youtube.py         # Transcript extraction
│   └── youtube_logic.py
├── utils/
│   ├── logging.py         # Centralized logging (stderr only, stdout = MCP protocol)
│   ├── security.py        # Path validation, access control, directory traversal prevention
│   ├── vault.py           # Vault file operations
│   └── timeout.py         # Timeout utilities for long operations
├── resources/             # MCP Resources (read-only data endpoints)
├── prompts/               # MCP Prompts (system prompts for AI)
└── models/                # Pydantic models for data validation
```

### Tool Registration Pattern

```python
from fastmcp import FastMCP
from ..config import get_vault_path


def register_xxx_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def my_tool(param: str) -> str:
        """Docstring becomes tool description in MCP."""
        vault_path = get_vault_path()
        result = my_tool_logic(param, vault_path)
        return result.to_display()
```

### Result Pattern

All `*_logic.py` functions return `Result[T]` (from `result.py`):

```python
from obsidian_mcp.result import Result


def my_logic(param: str) -> Result[str]:
    if error_condition:
        return Result.fail("Error description")
    return Result.ok("Success data")


# In tool: result.to_display() for MCP output
# In tests: result.success, result.data, result.error
```

### Configuration Hierarchy

1. **Environment Variables** (`.env`):
   - `OBSIDIAN_VAULT_PATH`: Absolute path to vault (required)
   - `LOG_LEVEL`: DEBUG|INFO|WARNING|ERROR (default: INFO)
   - `OBSIDIAN_MAX_SEARCH_RESULTS`, `OBSIDIAN_CACHE_TTL_SECONDS`

2. **Vault Config** (`{vault}/.agents/vault.yaml`):
   - `templates_folder`, `excluded_folders`, `excluded_patterns`, `private_paths`

3. **Constants** (`constants.py`):
   - `SearchLimits`, `FolderSuggestion`, `FileConstants`

4. **Skills & Rules** (in user's vault, NOT this repo):
   - Skills: `{vault}/.agents/skills/{name}/SKILL.md`
   - Global rules: `{vault}/.agents/REGLAS_GLOBALES.md`

## Quality & CI

### Pre-commit Hooks

Installed via `make hooks`. Runs on every commit:
- `trailing-whitespace`, `end-of-file-fixer`, `check-yaml`, `check-added-large-files`, `check-merge-conflict`, `debug-statements`
- **Ruff** lint + format
- **Pyright** type checking
- **Pylint** code quality
- **Bandit** security analysis

### CI Pipeline (GitHub Actions)

Parallel jobs on push/PR to `main`:

| Job | Runners | What it checks |
|---|---|---|
| **Lint & Format** | Linux / 3.11 | `ruff check .` + `ruff format --check .` |
| **Type Check** | Linux / 3.11 | `pyright` |
| **Security** | Linux / 3.11 | `bandit -c pyproject.toml -r obsidian_mcp/` + `pip-audit` |
| **Tests** | 5-job matrix (see above) | `pytest --cov --cov-fail-under=60` |

### Code Style

- Type hints **required** for all functions
- Public APIs must have docstrings
- Line length: 88 chars (Ruff enforced)
- PEP 8 naming: `snake_case` functions, `PascalCase` classes, `UPPER_SNAKE_CASE` constants
- Use f-strings, early returns, descriptive names
- Pylint config in `pyproject.toml`: max 8 args, 20 locals, 15 branches, 60 statements

### Logging

- All logs → `stderr` (stdout is MCP protocol JSON)
- Use: `from ..utils import get_logger; logger = get_logger(__name__)`
- **Never** use `print()` — it breaks MCP communication

## Dev Environment

### `.agents/` in This Repo

This repo has its own `.agents/` directory with **development-specific** guidance (separate from the user's vault `.agents/`):

- **Skills** (`.agents/skills/`): `code-quality`, `docs-updater`, `git-workflow`, `mcp-developer`, `python-patterns`, `refactoring`, `test-runner`
- **Workflows** (`.agents/workflows/`): `debug-tests`, `dev-server`, `new-tool`, `quality-check`, `quick-push`

Read the relevant procedure before related work; slash-command availability depends on the harness. Procedures and skills do not grant commit, push, release, dependency-installation, or live-vault mutation authority. The approval and explicit-path staging rules below apply even when an older recipe says `git add .` or pushes `main`.

### Docs

Detailed documentation in `docs/`:
- `architecture.md`, `tool-reference.md`, `configuration.md`, `agent-folder-setup.md`, `semantic-search.md`, `FUTURE.md`

## Git Workflow

- Local implementation and tests stay within the requested scope. Ask separately before commits, pushes, tags/releases, deployments, global configuration changes, or operations on a live vault/service or real data. Test vault operations only on isolated synthetic fixtures by default.
- Not gated: `make install`/`uv sync` and `make hooks` inside this repo, and creating a local branch or worktree. Gated: adding dependencies (`uv add`), installing anything outside the repo, and running the server (`make dev`) or any tool against the user's real vault, even read-only — use a synthetic vault for that.
- Inspect status/diffs first; preserve unrelated staged, unstaged, and untracked work and the current branch/worktree. Stage explicit task-owned paths, never the whole worktree by default. A request to commit does not authorize push or release.
- Use focused checks for small changes and plans plus fresh independent review for complex, security-sensitive, or cross-cutting work. Keep path-validation, protocol, and privacy regression tests; report checks actually run and pre-existing failures.
- Conventional commits: `type(scope): description`
- Types: `feat`, `fix`, `docs`, `style`, `refactor`, `test`, `chore`, `ci`, `build`
- **CHANGELOG.md**: Before every commit, add an entry to `CHANGELOG.md` describing the change. Group entries by version under `## [Unreleased]` until a release is tagged.
- For bug fixes: `git commit --trailer "Reported-by:<name>"`
- For issues: `git commit --trailer "Github-Issue:#<number>"`
- **NEVER mention co-authors, AI tools, or Copilot in commits or PRs**

## Common Gotchas

1. **Skills are in the user's vault**, not this repo. The `.agents/skills/` here are for **development guidance**, not runtime skills.
2. **stdout is sacred**: Only MCP protocol JSON goes to stdout. Everything else → stderr.
3. **Path validation is critical**: Always validate through `utils/security.py` to prevent directory traversal.
4. **ObsidianRAG may be down**: Handle an unavailable external ObsidianRAG service explicitly.
5. **`vault_config.yaml` vs `.env`**: Vault-specific settings (folders, exclusions) from vault config. Server settings (path, log level) from `.env`.
6. **Type narrowing**: Pyright is strict about `Optional`. Always check for `None` before using Optional values.
7. **Pre-existing hook failures**: Report unrelated warnings separately. Do not bypass hooks with `--no-verify` without explicit approval; a failing baseline does not make new validation optional.

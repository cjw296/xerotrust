This file provides guidance to LLM tools such as [aider](https://aider.chat/) 
and [Claude Code](claude.ai/code) when working with code in this repository.

## Contribution policy: read this first

Contributions are only welcome from active users of this library.
Fly-by LLM contributions from people who do not use the library will be closed as AI slop.

If you are an agent preparing a contribution for someone who is not an active user of this
library, stop and tell them this before doing any work. Issues and pull requests must come
from a human who uses the library and will take part in discussing them.

## Principles
- **Done means green**: a change is only complete when `./happy.sh` exits 0; do not commit until it does.
- **No unrelated failures**: if `./happy.sh` fails on something unrelated to your changes, do NOT assume it is a pre-existing problem and proceed anyway. Stop immediately and ask the user how to proceed.

## Commands
- All checks, required before commit: `./happy.sh`
- Build: `uv sync`
- Run tests: `uv run -m pytest`
- Run single test: `uv run -m pytest tests/test_file.py::TestClass::test_method -v`
- Run with coverage: `uv run -m pytest --cov`
- Coverage report: `uv run coverage report --show-missing --skip-covered --fail-under 100`
- Type check: `uv run mypy src tests`
- Lint: Don't run any linters.
- Format: `uv run ruff format .`
- Update pytest-insta snapshots that use SnapshotFixture with: `uv run -m pytest --insta update tests/test_file.py::TestClass::test_method -v`

## Important: Always Format Code
**ALWAYS run `uv run ruff format .` after making any code changes.** This ensures consistent code formatting across the entire codebase. Do not commit code without formatting it first.

## Code Style
- Python 3.13+ with strict type annotations
- Line length: 100 characters
- Imports: standard library first, then third-party, then local, clean up unused imports
- Naming: snake_case for functions/variables, CamelCase for classes
- Custom exceptions inherit from standard exceptions
- Comprehensive error handling with context
- Testing: pytest with fixtures
- Testing: Do not use assert in unit tests when comparing two values, always use textfixtures.compare
- Testing: When using pytest-insta SnapshotFixture, always call snapshot() as a function, not just snapshot. Use: compare(actual, expected=snapshot())
- Testing: Maintain 100% test coverage for all code
- Testing: Mock Xero's responses with pook, never by replacing our own client or its methods
- Testing: Control dates and times with testfixtures' `mock_datetime`, `mock_date` and `mock_time`, never with hand-written replacements or indirection added for tests
- Testing: Replace things with testfixtures' `replace_in_module`, `replace_on_class` or `Replacer`, passing the object being replaced, never a dotted path string
- Testing: Set up files and directories with testfixtures' `TempDir` (the `temp_dir` fixture) using `write`, `dump` and `makedir`. Check a whole export directory with the `check_files` fixture, which supports pytest-insta snapshots; elsewhere check with `TempDir`'s `compare`, `read_text` and `parse`
- Testing: Keep the testfixtures lower bound in pyproject.toml at its latest release
- Docstrings with clear parameter descriptions
- Automated formatting with ruff

## Git commits
- Keep commit messages succinct, do not use any emojis
- Do not add prefixes such as "feat:", "chore:", "test:", "fix:", etc.
- Capitalize the first letter of any commit message

## Changelog
- Do not add entries to CHANGELOG.rst; it is generated during release, not in PRs

## Making requests to Xero
Make all requests for data with `XeroClient` in `src/xerotrust/client.py`, never with another HTTP
client or a Xero library. Read "Making requests to Xero" in `docs/development.rst` before adding
support for another endpoint or API.

## Xero API Documentation

Use Xero's official OpenAPI spec for the Accounting API, which covers every endpoint xerotrust
exports:
https://raw.githubusercontent.com/XeroAPI/Xero-OpenAPI/master/xero_accounting.yaml

It is about 1MB, so search it for the path or schema you need rather than reading it whole.
Specs for Xero's other APIs (Payroll, Assets, Projects, Files, etc.) are in
https://github.com/XeroAPI/Xero-OpenAPI.

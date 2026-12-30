# Contributing

Thank you for helping. Issues and pull requests can be in English or French.

## Report a problem

Open an issue with the **Bug report** form. The most useful detail is the exact sentence you said, what
VAIVOX showed, and the command you expected.

`VAIVOX.log` and `telemetry.jsonl` contain what you said to VAIVOX. Read them before you attach them, and
never post an API key.

## Change the code

1. Install [uv](https://docs.astral.sh/uv/), then run `uv sync`.
2. Read [AGENTS.md](AGENTS.md): it explains the architecture and its rules, for people and AI agents.
3. Run the checks that CI runs:

   ```console
   uv run ruff check .
   uv run ruff format --check .
   uv run mypy
   uv run lint-imports --config pyproject.toml
   uv run pytest
   ```

[DEVELOPMENT.md](DEVELOPMENT.md) explains how to run VAIVOX from source and build the executable.

Two rules matter most:

- **Never fire a wrong command.** When in doubt, VAIVOX sends nothing. Any change to the matching must keep
  `wrong_match == 0` in `tests/eval`, and a sentence that failed for real should be added there.
- **Never commit data that comes from VAICOM**, such as its keyword list. It is generated on each user's
  computer ([ADR-0005](docs/adr/0005-no-redistribution-of-vaicom-derived-data.md)).

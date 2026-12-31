# ADR-0016: Let AI agents install and control VAIVOX

**Status:** Accepted
**Date:** 2026-12-31
**Deciders:** Project owner (Aigle_2)

## Context

ADR-0010 lets agents inspect VAIVOX. Three things were missing:

- **Installing.** The steps are spread over the README and two guides, some only a person can do, and
  nothing tells an agent what is already done.
- **Acting.** The MCP server is a separate process that only reads saved files. It does not know the
  current mission or aircraft, and cannot send a command. The HTTP API can, but agents would have to
  write their own requests.
- **Starting the MCP server.** It only ran from the source tree, while users have a ZIP.

## Decision

- **An installation check** (`infrastructure/diagnostics/installation.py`), as `vaivox --check-install`
  and as the `check_installation` MCP tool. It changes nothing. Each problem says what to do and
  **who can do it**, agent or user. It says whether an API key is set, never its value.
- **The MCP server talks to the running app through the HTTP API** (`infrastructure/api/live_client.py`).
  `api_enabled` and `api_actions_enabled` therefore stay the only switches, both off by default, and
  the user turns them on. Reading falls back to the saved files and says so.
- **`GET /commands`** lists what the pilot can say now, so agents use real wordings.
- **Requests from web pages are refused** (`Origin` header, or a `Host` that is not this computer).
  More people will turn the API on, and any site open in a browser can post to 127.0.0.1.
- **The wheel carries the default files**, so `uvx` runs the MCP server without a source tree.
- **One guide**, `docs/AI_AGENTS.md`, for every agent. `llms.txt` and the Claude Code skill lead to it,
  and the release ZIP carries it as `AGENTS.md`.

## Options considered

- **An MCP server inside the app.** No second process, but it adds a web server and its dependencies
  to the executable, for a few users.
- **An installer that does everything.** The changes inside VoiceAttack and the API key must stay with
  the user, so a person would still be needed.

## Consequences

- An agent can go from nothing to a tested installation, and asks the user only for what it cannot do.
- `send_command` acts in the game. It relies on the two switches, on the MCP client asking for
  approval (the tool is marked as destructive), and on its description.
- A new endpoint or requirement must be added to the check and to the guide.

---
name: vaivox-install
description: >-
  Install, configure, or repair VAIVOX on the user's Windows computer, or connect an AI agent to
  it. Use when the user wants to set up VAIVOX, when something is missing (plugin, API key, VAICOM
  keywords, DCS menu), or to allow an agent to send DCS commands. Triggers: "install VAIVOX", "set
  up VAIVOX", "VAIVOX does not start", "check my VAIVOX install", "connect Claude/Codex to VAIVOX".
---

# Install VAIVOX

Read [docs/AI_AGENTS.md](../../../docs/AI_AGENTS.md) and follow it: rules first, then the steps.

Start with the check, which changes nothing: the `check_installation` MCP tool, or

```bash
uv run vaivox --check-install
```

Do the steps marked `agent`, guide the user through those marked `user`, then check again.

When a command is not recognized although everything is installed, use the `vaivox-debug` skill.

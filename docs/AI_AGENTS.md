# VAIVOX for AI agents

You are an AI agent, and a user asks you to install, repair, or use VAIVOX. This guide is for you.
To change the code of VAIVOX, read [AGENTS.md](https://github.com/Aigle-2/VAIVOX/blob/main/AGENTS.md)
in the repository instead.

## What VAIVOX is

A Windows app that turns push-to-talk speech into commands for the flight simulator DCS World.

```text
push-to-talk button -> VoiceAttack 2 (VAIVOX plugin) -> VAIVOX records and transcribes
  -> VAIVOX finds the command -> VoiceAttack -> VAICOM -> DCS
                              -> DCS directly, for the mission's F10 menu
```

| What | Where |
| --- | --- |
| User settings | `%LOCALAPPDATA%\VAIVOX\settings.cfg`: one `key=value` per line, only the changed keys |
| Default settings, all explained | `settings.cfg` beside `VAIVOX.exe`. Do not edit it. |
| Log | `%LOCALAPPDATA%\VAIVOX\VAIVOX.log` |
| History of what was said and sent | `%LOCALAPPDATA%\VAIVOX\telemetry.jsonl` |
| Plugin | `%APPDATA%\VoiceAttack2\Apps\VAIVOX` |

VAIVOX reads its settings when it starts: restart it after a change.

## Rules

- **Never ask for an API key in the chat**, and never write one in a file. The user runs
  `Set STT API Key.cmd` themselves.
- **Send a command to DCS only when the user asks for that command.** It acts in their game.
- Ask before turning on `api_enabled` or `api_actions_enabled`: they open VAIVOX to you.
- Ask before starting VAIVOX for the first time: it adds a block to a DCS file,
  `RadioCommandDialogsPanel.lua`, to read the mission's F10 menu. With
  `vaicom_f10_live_menu=false` it does not.
- What the user said, in the log and the history, is private. Do not send it elsewhere.
- Do not close VoiceAttack, VAIVOX, or DCS without asking.

## Install

### 1. See what is there

The check changes nothing. It lists every requirement, the step to take, and who can do it:
`agent` or `user`.

- With the MCP server ([below](#connect-to-vaivox)): call `check_installation`.
- From the release folder, in PowerShell:

  ```powershell
  Start-Process -Wait .\VAIVOX.exe -ArgumentList '--check-install', 'report.json'
  Get-Content report.json
  ```

- With [uv](https://docs.astral.sh/uv/), without downloading the release:

  ```powershell
  uvx --python 3.12 --from "vaivox @ git+https://github.com/Aigle-2/VAIVOX" vaivox --check-install
  ```

- From the source tree: `uv run vaivox --check-install`.

The exit code is 0 when nothing is `missing`. A `warning` can wait. An `unknown` is a question for
the user.

### 2. Get the release

No developer tool is needed. Extract the ZIP where the user wants to keep VAIVOX, and keep the
folder whole.

```powershell
$release = Invoke-RestMethod https://api.github.com/repos/Aigle-2/VAIVOX/releases/latest
$zip = $release.assets | Where-Object name -like 'VAIVOX*.zip' | Select-Object -First 1
Invoke-WebRequest $zip.browser_download_url -OutFile VAIVOX.zip
Expand-Archive VAIVOX.zip -DestinationPath .
```

### 3. Do the steps

| Step | Who | How |
| --- | --- | --- |
| DCS World, VoiceAttack 2 (2.1.8 or later), VAICOM Community | User | They have their own installers |
| Speech-to-text key | User | Double-click `Set STT API Key.cmd` |
| Or speech recognition without a key | Agent, if the user prefers it | `stt_backend=parakeet` in the user settings. The next start downloads a model (480 MB). |
| VoiceAttack plugin | Agent | Below |
| VoiceAttack options: speech recognition off, plugins on | User | [README, steps 1 and 2](https://github.com/Aigle-2/VAIVOX#configuring-voiceattack) |
| Push-to-talk buttons, VAICOM keywords | User | [VAICOM guide](https://github.com/Aigle-2/VAIVOX/blob/main/VAICOM%20PRO/VAICOM_INTEGRATION.md): give the steps one at a time |
| Start VAIVOX | Agent | `Start-Process .\VAIVOX.exe` |
| Start the flight | User | Click **Launch DCS** in VAIVOX: it opens VoiceAttack, then DCS, in the right order |

To install the plugin, ask the user to close VoiceAttack, then copy two files. Do not run
`Install VAIVOX VoiceAttack Plugin.exe` yourself: it needs administrator rights and waits for a key.

```powershell
$target = "$env:APPDATA\VoiceAttack2\Apps\VAIVOX"
New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item .\VoiceAttack\Apps\VAIVOX\* $target -Force
```

The user makes the changes inside VoiceAttack. Do not try to edit its files.

### 4. Check again

Run the check again, then ask the user to hold a push-to-talk button and say a command.
`recent_reconciliations`, or the last line of `telemetry.jsonl`, shows what VAIVOX heard and whether
VoiceAttack knew it (`match.matched`).

## Connect to VAIVOX

The MCP server works with any agent that supports MCP, on the user's Windows computer. It needs
[uv](https://docs.astral.sh/uv/).

| Agent | How |
| --- | --- |
| Claude Code, in the source tree | Nothing to do: `.mcp.json` declares the server. Approve it when asked. |
| Claude Code, anywhere | `claude mcp add --scope user vaivox -- uvx --python 3.12 --from "vaivox[mcp] @ git+https://github.com/Aigle-2/VAIVOX" vaivox-mcp` |
| Codex | `codex mcp add vaivox -- uvx --python 3.12 --from "vaivox[mcp] @ git+https://github.com/Aigle-2/VAIVOX" vaivox-mcp` |

Other agents, in their MCP configuration file:

```json
{
  "mcpServers": {
    "vaivox": {
      "command": "uvx",
      "args": [
        "--python", "3.12",
        "--from", "vaivox[mcp] @ git+https://github.com/Aigle-2/VAIVOX",
        "vaivox-mcp"
      ]
    }
  }
}
```

| Tool | What it does | Needs |
| --- | --- | --- |
| `check_installation` | What is installed, what is missing, who can fix it | |
| `list_commands` | What the pilot can say | `api_enabled` for the mission's F10 menu and the aircraft |
| `dry_run` | What VAIVOX would do with a sentence. Sends nothing. | `api_enabled` to see the command it would pick |
| `recent_reconciliations` | The last sentences: heard, corrected, sent, known or not | |
| `near_misses`, `metrics` | Sentences that keep failing, success rates | |
| `status`, `vocabulary` | Settings without secrets, loaded words | |
| `send_command` | **Sends a command to the game** | `api_enabled` and `api_actions_enabled` |
| `refresh_vocabulary` | Reads the commands of VAICOM again | `api_enabled` and `api_actions_enabled` |

`status`, `dry_run` and `list_commands` ask the running app first. Otherwise they read the saved
files and say so in `answered_by`.

### Allow access to the running app

Off by default. If the user agrees, add these lines to `%LOCALAPPDATA%\VAIVOX\settings.cfg`, then
restart VAIVOX:

```ini
api_enabled=true
api_token=<random text, for example from [guid]::NewGuid()>
```

Add `api_actions_enabled=true` only if the user also wants you to send commands. The MCP server reads
the token by itself.

### Without MCP

The same features are on `http://127.0.0.1:8765`, for programs on the same computer. Send the header
`Authorization: Bearer <api_token>`.

```powershell
$headers = @{ Authorization = "Bearer <api_token>" }
Invoke-RestMethod "http://127.0.0.1:8765/commands?search=startup" -Headers $headers
Invoke-RestMethod http://127.0.0.1:8765/reconcile/dry-run -Method Post -Headers $headers `
  -ContentType application/json -Body '{"text": "request startup"}'
```

Every endpoint is described in
[the vaivox-debug skill](https://github.com/Aigle-2/VAIVOX/blob/main/.claude/skills/vaivox-debug/SKILL.md).

## When a command does not work

1. `recent_reconciliations`: is `raw_text` what the user said? If not, speech recognition misheard.
2. `match.matched` is `false`: VoiceAttack has no such command. Look for the right wording with
   `list_commands`. If it is listed there, redo step 4 of the VAICOM guide.
3. `match.matched` is `true` but nothing happens in DCS: the problem is between VAICOM and DCS. Check
   the radio, its power, and the VAICOM log.
4. `match` is `null`: VoiceAttack did not answer, or the command went to the F10 menu, which confirms
   nothing. Run `check_installation`.
5. `destination` is `ogma`: the sentence went to the voice ATC Ogma, not to VoiceAttack.
   `dispatch.detail` says why, and `interpretation` what the language model made of it, if Ogma asked.
   The user can turn **Ogma bridge** off in **Settings**.
6. No new entry at all: the push-to-talk button does not reach VAIVOX, or nothing was heard. The end
   of `VAIVOX.log` tells which.

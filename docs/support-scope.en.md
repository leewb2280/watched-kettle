# Support scope

[한국어](support-scope.md) · [English](support-scope.en.md)

This page describes what the Pet + assistant edition shows for each tool and launch environment.
The current source version is **0.15.13 (beta)**. The verification history below describes the scope of past measurements and automated checks;
it does not mean that every combination has been verified in the current public installer.
Claude Code measurements date from 2026-10-04, with app version 0.14.0 at the time.

| Tool | Page |
|---|---|
| Codex | [Codex on this page](#codex) |
| Claude Code | [Claude Code support](support-claude-code.en.md) |
| Antigravity | [Antigravity on this page](#antigravity) |

## Verification levels

- **Measured**: observed by running the actual tool, with investigation records or user confirmation.
- **Automated**: confirmed only with synthetic events and regression tests, not yet with the actual screen or tool.
- **Unverified**: only the behavior expected from the code; never observed.

## Common

- Installation supports Windows 10 or later, 64-bit. Running from source supports only standard CPython 3.14.x; the development and CI baseline is 3.14.8.
- Each tool must be installed and signed in separately. The installer, uninstaller and app support Korean and English. The app also supports [custom language packs](language-packs.md), and a change applies after a restart.
- The **Pet only** edition does not connect to Codex, Claude Code or Antigravity. All per-tool pages apply to the **Pet + assistant** edition.
- If a connection fails, only that feature turns off, and the pet and the other tool's display keep working (fail-open, [ADR 0003 (Korean)](decisions/0003-fail-open-integrations.md)).
- Prompts, responses, commands, paths and tool output are not stored or logged ([Privacy and storage](privacy-and-storage.en.md)).
- Conversation discovery, the task queue and automatic execution exist in the source but are neither shown nor started in any edition.

## Codex

Shows the task status, conversation titles, project relationships and usage of the Codex Windows app.
Task status comes primarily from lifecycle hooks and, when needed, from read-only observation of status metadata events in the local session logs.
Usage is requested from the local Codex App Server. This app never approves permission requests on your behalf or runs tasks automatically.

| Feature | Behavior and verification scope |
| --- | --- |
| Task status and project bubbles | Shows working, needs attention, completed and failed. See [Project bubbles](user-guide.en.md#project-bubbles) for the detailed rules |
| Title click | Opens that conversation in the Codex app. Measured with Codex Windows x64 26.901.5003.0 in the 2026-09-05 review build. Not a guarantee for the current public installer or every other version |
| Navigation failure, unverified versions | Falls back to `Open Codex` or connection guidance. If only the Codex home opens, it is not treated as opening the exact conversation |
| Remaining limits and reset times | Shows the current account's limits returned by the local App Server. May be limited by the tool's installation, sign-in and response state |
| Token and task history | Distinguishes server account statistics from this device's log observations. Per-task figures that cannot be confirmed are shown as unmeasurable and never estimated |

To connect for the first time, right-click the pet → `Settings → Connections & diagnostics`, check `Codex enabled` and click `Connection checks`.
Review the changes before applying them, and follow any hook trust guidance.
The steps are in [First connection check](user-guide.en.md#first-connection-check), the measurement scope in [Usage](user-guide.en.md#usage),
and implementation notes in [Codex integration (Korean)](codex-integration.md). The conversation lookup and automatic execution described in the implementation notes are not part of the public feature list.

The supported tool versions and per-environment behavior of the current public installer need further real-environment review.
Past title navigation measurements and automated check results alone do not stand in for verification of the latest tool versions or installers.

## Antigravity

Shows task status, conversation titles, per-project usage and live multi-model limits for Antigravity CLI, IDE and app (added in 0.15.13).

| Feature | Behavior and verification scope |
| --- | --- |
| Task status and tool waits | Managed hooks (5 events in `~/.gemini/config/hooks.json`) and active-turn `transcript.jsonl` observation for working, completed, failed and waiting (`ask_question`, subagent and timer waits). Real-transcript reproduction of `ask_question` is unverified (covered by automated tests) |
| Titles and project grouping | Prefers `title` / `preview` from `conversation_summaries.db` (falling back to the first user prompt) and groups usage by `workspace_uris`. Verified against local CLI/DB schema and automated tests |
| Title click | Opens the workspace folder in VS Code for VS Code terminal sessions (`Open window`), brings forward or starts the Antigravity app for `app` / `ide` sessions (`Open app` / `Open window` label; the Antigravity 2.0 desktop app exposes no external deep link to open a specific conversation session), or opens the activity list for plain CLI sessions (`cli`). A CLI session inside Antigravity IDE's terminal with `TERM_PROGRAM=vscode` may be classified as `vscode-terminal` and open VS Code instead (unverified in real environment) |
| Remaining limits and reset times | Live model-group limits (Gemini Model, Gemini 4 Argon, Gemini 4 Carbon, Claude, GPT) collected from Antigravity CLI `statusLine`. Verified with observed CLI payload structure and automated tests. From 0.15.14, when `agy` is installed, limits also refresh through `agy usage --json` on a set interval (5 minutes by default) and after a task ends, even while you use only the app or editor. Conversion was checked against real `agy` output on one PC; the interval and backoff are verified by automated tests |

## Using multiple tools

- Source dots (purple for Codex, orange for Claude Code, teal for Antigravity) are added to bubbles, notifications and the tray whenever more than one enabled tool is in use. The settings home and notifications always show the source name.
- Even in the same folder, bubble cards are kept separate per source.
- Usage collection is turned on and off per tool. With all tools off, the usage widget is hidden.
- Actual simultaneous use of multiple tools has been confirmed only by automated checks (a real-environment installer review is planned).

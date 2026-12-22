# User guide

[한국어](user-guide.md) · [English](user-guide.en.md)

[Back to README](../README.en.md) · [Support scope](support-scope.en.md)

Start with installation and the first connection check. Task status and usage features are available in the **Pet + assistant** edition.
If you use the **Pet only** edition, see the basic pet controls and customization sections.

Screen and button names in this guide are the ones shown when the app is set to English.

## Contents

- [Installation and launch](#installation-and-launch) · [Updates](#updates) · [Quitting the app](#quitting-the-app) · [Uninstalling and data](#uninstalling-and-data)
- [Basic pet controls](#basic-pet-controls) · [Locking the pet and widget](#locking-the-pet-and-widget) · [Pet manager and trash](#pet-manager-and-trash)
- [Settings window and first connection check](#settings-window-and-first-connection-check) · [About page](#about-page) · [Turning tools on and off](#turning-tools-on-and-off)
- [Status display](#status-display) · [Project bubbles](#project-bubbles)
- [Usage](#usage)
- [Customization](#customization) · [Importing pets](#importing-pets)
- [Notification history and connections](#notification-history-and-connections)
- [Troubleshooting](#troubleshooting) · [Limitations](#limitations)

## Installation and launch

Download the installer and its `.exe.sha256` file from [Releases](https://github.com/leewb2280/watched-kettle/releases/latest).
Compare them as described in the [README's SHA-256 instructions](../README.en.md#quick-start), then run the installer.
The installer is not yet code-signed, so SmartScreen may show a warning. After checking the source and hash, you can proceed with More info → Run anyway.

Running the installer (`WatchedKettle-<version>-public-unsigned-setup.exe`) installs the app for the current user without administrator privileges.
First, choose the setup language (Korean or English). The app also uses the setup language at first. To change it, open `App settings` → `Language`, choose Korean, English or a custom language pack, and click `Restart app` at the right end of the language card's button row. The app restarts and reopens App settings. See [Language packs](language-packs.md).

1. **Edition**: choose `Pet only` or `Pet + assistant`. When you reinstall, the current edition is preselected.
   Switching from Pet + assistant to Pet only shows a notice that the hooks this app added will be removed.
2. **Tools** (Pet + assistant only): choose `Codex`, `Claude Code` and `Antigravity` separately. On a new installation, a tool is preselected
   if its settings folder (`~/.codex`, `~/.claude`, or Antigravity's folder under `~/.gemini`) exists on this PC. The app installs its hooks and shows usage only for the tools
   you choose, and does not read the files of tools you leave out. When you reinstall, the tools turned on in the app are
   preselected, and only your changes are applied. After installation you can change this at any time in [Turning tools on and off](#turning-tools-on-and-off).
3. **Shortcuts and startup**: choose a desktop shortcut and starting the app when you sign in to Windows. The startup checkbox
   shows the current registration and is applied only if you change it.

The Start menu gets a single `Watched Kettle` shortcut without a folder. The shortcuts and the startup entry point to
`WatchedKettle.exe` in the installation folder (a small launcher that opens the executable for your edition), so pinned
taskbar items and shortcuts keep working when you change editions.

A silent installation (`/SILENT`, `/VERYSILENT`) keeps the current edition, tools and startup setting. A new silent installation
installs Pet only, and even if you choose Pet + assistant, Claude Code and Antigravity stay off unless you pass `/CLAUDECODE=on` or `/ANTIGRAVITY=on`. On the command line you can choose
`/EDITION=pet-only|pet-assistant`, `/CODEX=on|off`, `/CLAUDECODE=on|off` and `/ANTIGRAVITY=on|off`. `/LANG=ko|en` skips the language selection.

### Updates

Startup can also be turned on and off in `App settings` in the settings window. Updates are checked in `Version & updates` on the same page.
Click `Check for updates`; if a new version is available, the app shows the download size. Click `Update`. Whenever possible the app downloads only the
changed files and prepares the new program next to the current one (`Preparing the update…`). The pet then says
"Installing the update. The app will restart shortly.", the app quits, and the new version starts within a few seconds.
If only the changed files cannot be used (an old version, a failed preparation and so on), the app downloads the installer for your edition,
installs it without showing a window, and restarts in 20–30 seconds. Your edition, tools, settings and pets are kept. If installation fails, an error window appears.

With `Check for updates automatically` (on by default), an installed copy checks for a new version when the app starts (1 minute after start once an hour has passed since the last check, otherwise once that hour has passed) and once a day while running. When it finds one, the pet
says "A new version is available" once, and `Check for updates` in the tray menu changes to `Get new version (v<version>)`. While bubbles are
off or snoozed, or while the pet is hidden, the app shows this only in the tray and the settings window, without a bubble. A failed check is not reported;
the app tries again later. With automatic checks off, the app checks only when you click `Check for updates`.

Since 0.15.10, when `Install updates automatically` (on by default) is also on, the app downloads the changed files of a version an automatic check finds
in the background and prepares the new program next to the current one. The app does not restart; the pet says "A new version is downloaded" once.
The new version takes over the next time the app starts (after restarting the PC, or quitting from the tray and starting it again). To switch right away,
click `Restart now` in `Version & updates`. If the changed files alone cannot be used and the installer is needed, the app does not download it on its own;
it only tells you, as before, and installs when you click `Update`. With automatic installs off, the app only tells you about new versions.
`Check for updates` in the tray menu opens the version row in `App settings` and starts a check right away.

The first time you start the app after an update, the pet says "Updated to v<version>" once. See what changed on the `About` page in the settings window.

### Quitting the app

The settings window's X hides only the settings window; the pet keeps running. To quit the pet as well, choose
`Quit` from the pet's right-click menu, `Quit pet app` at the bottom of the settings window's left menu, or `Quit` from the tray menu.

### Uninstalling and data

Uninstall through Windows Installed apps. The uninstaller removes this app's hooks and startup entry, and deletes only the data you choose:
`Keep my data` (default), `Delete history only` or `Delete everything`. `Delete history only` appears only when assistant history exists, and keeps your pets and settings.
If the app left no data, the uninstaller asks only for confirmation, without the data options.

If the pet is running during installation, upgrade or uninstallation, the setup program first closes the pet and the settings window normally. If they do not close within
10 seconds, it asks whether to force them to close; choosing `No` stops without changing anything. A silent run forces them to close without asking.
If another program is using the app data, `Delete everything` deletes nothing and stops the uninstallation; close that
program and uninstall again. Whatever stops an uninstallation, the app stays installed and you can uninstall it again.

## Basic pet controls

- Left-drag: move the pet
- Left double-click: wave and open the settings home (default). In `Customize → Pet → Behavior`, `Double-click action` can be changed to `Open VS Code`, `Open Codex`, `Open Claude Code`, `Open Antigravity` or `Wave only`.
- Right-click: settings window, display, movement and quit menu
- Tray left-click: show or hide the pet
- Tray right-click (Pet + assistant): current status and usage, active projects and recent notifications,
  `Snooze notifications` · `Hide pet` · `Lock pet` · `Lock widget`, `Open home` · `View usage` · `Settings` · `Check for updates`, `Quit`
- Tray right-click (Pet only): `Hide pet` · `Lock pet`, `Settings` · `Check for updates`, `Quit`
- Tray icon: the pet's face gets a dot for working (blue), needs attention (ochre) or failed (russet).

### Locking the pet and widget

If the pet or the usage widget covers another app's buttons or text, lock it so that clicks pass through it to the window behind.
A locked pet stays visible, moves and follows the pointer with its gaze, but dragging, double-clicking and the right-click menu do not work.

- Lock the pet: `Lock pet` in the pet's right-click menu, `Lock pet` in the tray menu, or `Lock pet` in `Customize → Pet → Behavior`
- Lock the widget (Pet + assistant): `Usage widget → Lock widget` in the pet's right-click menu, `Lock widget` in the tray menu, or `Lock widget` in the widget settings
- Unlock: clear the check in the tray menu, turn it off in the settings window, or press your shortcut again.
  The widget lock can also be turned off from the pet's right-click menu.
- Shortcuts: in `Pet lock shortcut` or `Widget lock shortcut`, click `Set shortcut` and press the key combination you want.
  It must use Ctrl or Alt with a letter, digit or F1–F24 key, and no shortcut is set at first. Pressing it in any app
  turns the lock on or off. If another app already uses the combination, `Another app already uses this shortcut. Choose a different one.` appears;
  choose another combination. The pet lock and the widget lock cannot share a combination.
- In Pet + assistant, turn on `Let clicks pass through bubbles with buttons too` to make bubbles with buttons click-through while the pet is locked.
  It is off by default, so bubble buttons stay clickable.

The lock state and shortcuts are kept when you switch pets or restart the app. However, if the tray is unavailable and
no pet lock shortcut is set, there would be no way to unlock the pet, so the pet starts unlocked for that run.

## Pet manager and trash

In `Customize → Pet → Manage pets`, add pets, search them by name, or filter them by All, Shown or Hidden.
`Show in list` controls whether a pet appears in the selection list and the tray; it is separate from the pet you are using. The current pet cannot be hidden.
Changes are saved immediately. Reorder pets in the full list by dragging or with the up and down buttons.

- Move a pet you added to the trash from its More menu. If it is in use, choose a replacement pet first. Undo is offered right after the move. Bundled pets and pets from external paths can be hidden instead of deleted.
- The trash is separate from the Windows Recycle Bin and is never emptied automatically. Restoring a pet brings back its own settings, its visibility and, when possible, its previous position, and keeps your current pet. If a pet with the same ID or folder already exists, nothing is overwritten.
- `Delete permanently` and `Empty trash` delete the package and that pet's own settings after confirmation. They do not delete the external image you originally imported, other pets, app settings or history. If a pet with the same ID is back in the list, only the files in the trash are deleted and the listed pet's settings are kept.
- With `Select`, you can move, restore or permanently delete several items in the current search, filter and page. Changing the page or the conditions clears the selection. The trash shows 50 items per page.
- For a batch operation, you can follow its progress, successes and failures, and stop the remaining items. Completed items stay done. If you hide and reopen the settings window, the progress is still there. When the app quits, items that have not started are not resumed automatically.
- A locked file or a restore conflict leaves a failed item; fix the cause and try again. Damaged or unreadable records are reported rather than deleted. Importing the same pet again suggests restoring it from the trash.

## Settings window and first connection check

The settings window's left menu is divided into `Home`, `Assistant` (Usage, Notification history, Connections & diagnostics), `Customize` (Pet, Bubbles, Widget), `About` and `App settings`.
The Pet only edition also has `Home`, plus Pet and Bubbles under `Customize`, `About` and `App settings`. `Assistant` and `Customize` are group headings, not items you select.
Drop-downs, sliders and the tabs at the top of a page do not change with the mouse wheel; use clicks or the keyboard.
A closed settings window frees its memory after one minute; reopening it after that takes about half a second. It reopens on the tab you last viewed while the app has been running.
Turning off `Settings window hardware acceleration` (on by default) in `App settings → Performance` saves about 120 MB while the settings window is open. Transitions and blur effects may be less smooth, and the change takes effect when you close and reopen the settings window.

In both editions, `Home` shows the current pet, customization shortcuts and the double-click action. In Pet + assistant, it also brings together notifications to review, active conversations, remaining limits (in separate Codex, Claude Code and Antigravity areas) and the connection status of the tools in use,
with links to each page. `Open home` in the tray opens Home.

### About page

`About` shows the version and edition, what's new in this version, links to the GitHub repository, bug reports and licenses, and the licenses of the open-source components included in the app.
Links open in your default browser. `Changelog` opens the list of Releases for every version.
In an installed copy, `Open licenses folder` opens the folder containing the full text of each license.
The first time you start the app after an update, the pet says "Updated to v<version>" once per version and points you to What's new on `About`.
If bubbles are off or snoozed at that time, the message is not shown and is not repeated later.

### First connection check

1. Right-click the pet and open `Settings`. Task status requires the `Pet + assistant` edition.
2. Install and sign in to the Codex, Claude Code or Antigravity tools you want to connect, then open `Connections & diagnostics` in the settings window.
3. Check the `Codex enabled`, `Claude Code enabled` or `Antigravity enabled` switch for each tool you use. If it is off, turn it on, review the changes and click
   `Apply changes`. The installer wizard selects Codex and Claude Code only; Antigravity is enabled in `Connections & diagnostics` or with `--configure-integrations --antigravity=on`.
4. Restart any Claude Code or Antigravity sessions that were already open and run a new task.
   In `Connection checks`, confirm that a recent event was received. For Codex, follow any hook trust guidance in the check results.
5. Turning on `Claude Code enabled` or `Antigravity enabled` also turns on its limit-fetching switch (`Collect Claude Code limits` / `Fetch Antigravity limits`) in the same place. To turn off only the limits, turn off that switch.
   Claude Code limits arrive after the first response in a terminal session with a supported claude.ai Pro or Max subscription (using only the VS Code extension panel does not update them); Antigravity limits arrive from `statusLine` in Antigravity CLI sessions, and when `agy` is installed they also refresh on a set interval while you use the app.

The Pet only edition has no connection page. The pet keeps running if a connection fails.

### Turning tools on and off

In `Connections & diagnostics`, turn **Codex enabled**, **Claude Code enabled** and **Antigravity enabled** on and off separately. Before applying, the app shows what will change.

- Turning a tool on adds only this app's hooks to that tool's user settings and shows its task status and usage. It turns on even if the tool's
  settings block hooks; a notice then says that activity display is limited. Codex reports some status from its task logs even without hooks.
- Turning a tool off removes the hooks this app added (for Claude Code, including the status line that collected limits), stops reading that tool's files,
  and hides it from Home, Usage, history, the tray and the widget. Cards that looked active are cleared too. Saved usage history stays and
  reappears when you turn the tool back on. `Open Codex`, when explicitly chosen as the double-click action, is independent of this switch.
- A tool that is off shows only its switch and a short description in Connections & diagnostics.
- If the hooks of a tool that is on are removed or changed, the pet says in a bubble that the tool "was disconnected", and the first line of the tray menu and
  `Connection` on the settings home show it as well. Clicking it opens `Connections & diagnostics`. Until it is fixed, you are told once each time the app starts.
- Hooks that point to another Watched Kettle copy on this PC (the installed app or a source run) are not treated as disconnected, because the copies share
  one event folder and task status still reaches this app. `Connections & diagnostics` shows "Connected through another Watched Kettle copy" with
  `Switch to this copy`. If you will remove or move that copy, switch first.
- If you install Codex or Claude Code after installing the app, you are told once that it "was found". Tools that already existed at installation are
  not suggested again.

See [Support scope](support-scope.en.md) for supported environments and verification levels, and
[Notification history and connections](#notification-history-and-connections) for the detailed checks.

## Status display

- `idle`: waiting
- `running`: working or running a tool
- `review`: thinking or summarizing results
- `waiting`: waiting for your confirmation or permission
- `jumping`: task completed
- `failed`: task ended in failure

A single failed tool is not shown as a failed task. A notification for a completed main task stays even while
other tasks are running.

## Project bubbles

Project bubbles show working, needs-attention and completed conversations together.
Up to three project cards are shown; see the rest with the "more projects" row.
One usage or system notice and one reminder are kept separately.

The header reads `Completed N · Needs attention N · Working N`, hiding any count of 0.
Project names and status counts are shown on one line without truncation. If the header needs more room, the bubble widens beyond the theme's maximum width,
and the header's text shrinks only when it would exceed the screen width itself. When the text gets shorter, the width shrinks again.
Counts include conversations below the scroll. Conversations are sorted completed → needs attention and failed → interrupted → working and reviewing,
newest first within a status group. Tool activity or a title update alone does not change the order.
The first two rows are fully visible, and the rest scroll vertically inside the same bubble.
With a single row, the bubble gets shorter; on small screens it shrinks to one row's height and scrolls.
The header stays fixed, and if a new completion arrives while you are scrolled down, the conversation you were looking at stays in place.

A status badge appears to the right of each title. Completed is green, needs attention is yellow,
failed is red and interrupted is gray; working and reviewing are plain text without a background.
The width adjusts to the title, header and buttons, and titles are truncated after two lines.
Hover over a title, or use accessibility features, to read the full title.
While connected normally, titles are refreshed about every 3 seconds. If a lookup fails, the last good title is kept;
`Codex conversation` is shown only when no title has been received yet. Completed conversations on display are refreshed as well.

A new conversation first checks its project and joins the existing bubble. Only the first placement waits, for at most 1 second;
if the project is still unknown, it is gathered into a single `Finding project` bubble. This differs from
`Conversations without a project`, which means the conversation was confirmed to have no project. The pet's reaction to a starting task does not wait.

If no new activity arrives for 60 seconds during normal work or 180 seconds during a tool run, the row is not removed right away but
shown in gray as `No response`. The header counts it separately, and the row returns to its
original state when new activity arrives. If there is still no new activity 15 minutes after the last one, the row is removed
without being recorded as completed or failed. A successful title lookup alone is not taken as progress.
Conversations that need attention are waiting for your response, so this time limit does not apply to them.
An asynchronous question raised during a task is also shown as `Needs attention`. Even if the task continues right after the question,
it stays until the next user message in the same conversation. If there are several questions,
each user message clears the oldest one.

When a compaction start signal arrives, the row shows `Compacting context` and is counted as working in the header.
The usual 60- and 180-second limits do not apply during compaction. If no end or clear
resumption of work is detected within 10 minutes of the start, the row switches to `No response`, and it is removed 15 minutes after the start.
An end signal or a normal tool run returns it to normal; confirmation requests, completion, failure and interruption take priority.
A title update, a reconnection or an ordinary heartbeat alone is not taken as the end of compaction.
Where the compaction start hook is not delivered, compaction is not assumed, so the usual inactivity display may apply.

When a Codex task stops with an error, the badge shows the reason: `Usage limit`, `Rate limit`, `Budget limit`,
`Conversation too long` or `Server error`, and `Failed` when the reason is unknown. When the usage limit's reset time is known,
the badge shows when you can use Codex again. Hover over the badge for an explanation. Error messages are not stored.
While Codex waits for subagents, waits for a set time, or works in plan mode, the row says so.

A tool result that arrives without a task start is not shown as a new task. A result that arrives late after completion does not
turn the completed display back into working. If you start the pet in the middle of a task, progress can be detected from a tool start
that carries the conversation and call identifiers and arrives after collection begins. A conversation whose end was already confirmed is shown
as working again only after a new task start or another task turn is confirmed.

Rows whose end is not confirmed are not removed by time alone; they stay until an explicit end, an app restart or a confirmed account reset.

Bubbles stack in one column above the pet. At the edge of the screen, they stop moving only in that direction
and follow again when the pet moves back inside. Moving the pet and periodic updates reuse the existing windows and rows.
If the pet would cover the titles at a top corner, the bubble column moves to the free space beside it.
If both sides are too narrow, it uses the space below, and it returns to the usual position above when there is room.

### Completion display and history

When a main task completes normally, its conversation row shows a green `Completed` badge and an X.
The row background and the header's completed count are highlighted for 15 seconds by default; after that only the green badge remains.
The row is cleared at most 5 minutes after completion, and clicking X closes only that completion.
If the next task starts in the same conversation, the row returns to `Working` right away without clicking X.
Conversation rows are never duplicated, and the project bubble closes when no conversations remain.

Clicking a Codex conversation title opens that conversation in the Codex app. For Claude Code, it depends on where the conversation runs.
A conversation in the VS Code extension panel tries to open in the panel (`Open conversation`; the actual click behavior is unverified). A conversation in the VS Code integrated terminal
brings forward the VS Code window for its folder (`Open window`). For a conversation running in another terminal, the app cannot find that window,
so it opens the activity list in the settings window (`View list`). A running terminal conversation is never reopened elsewhere.
A conversation started in the Claude desktop app brings forward or starts the Claude app (`Open app`). It does not go to that conversation inside the app,
and if the app cannot be found, the activity list opens.
For Antigravity, a conversation in a VS Code integrated terminal brings forward the VS Code window for its folder (`Open window`), an Antigravity app conversation opens the Antigravity app (`Open app`), an IDE conversation opens Antigravity (`Open window`), and a plain CLI conversation opens the activity list (`View list`).

If Claude Code finishes its response while leaving background commands or subagents running, it is reported as complete right away and the row shows `Complete · Background: N`.
When the background work ends and Claude Code picks up the results, the row shows working again, and `Complete` is shown once more when it finishes.

When you use more than one of Codex, Claude Code and Antigravity, source dots (purple for Codex, orange for Claude Code, teal for Antigravity) appear before the card and notification headings.
With only one tool, no dot is added. Hover over a heading to see the source name.

Clicking a title only opens the conversation. Whether the link request succeeds or fails, or opens the Codex home instead,
the completion display stays, and the app does not guess whether you have read it. Failure, interruption, subagent completion and disconnection are
not recorded as normal completions. Failures and interruptions keep their usual display time.

Past completions are listed in `Recent activity` on the `Notification history` page in the settings window, with the completion time, conversation title, completion status and Open conversation.
X, the 5-minute expiry and the next task start only clear the bubble display; they do not delete the history.
Completion history keeps the latest 100 entries in memory only, and completions on display are managed separately from this limit.
The history is cleared when the app restarts or when an account change or sign-out is confirmed. A temporary break in the title lookup connection does not clear active rows or history. Titles and identifiers are not newly written to disk.
There is no separate completion card, recent-completion badge or dedicated list window.

`Completion highlight` under `Display time` defaults to 15 seconds, with a range of 5–60 seconds, and keeps the existing settings key.
It is independent of the shared time, and a changed value applies from the next completion. The 5-minute limit for completed rows is fixed.
Time keeps running while notifications are off or snoozed or the pet is hidden, and expired completions are not shown again when you return.

### Display time for other notifications

Failure and interruption results, usage, system notices and reminders use a shared display time, 8 seconds by default.
Adjust `Shared display time` between 5 and 60 seconds under `Display time` in `Customize → Bubbles`.
Turning on `Use custom time` for a type in the same area starts from the time currently in effect
and lets you set that type alone to 5–60 seconds. Turning the switch off removes the custom value, so failures, general notices and reminders use the current
shared time again and the completion highlight uses its own default of 15 seconds.
`Reset per-type times` removes all four custom values while keeping the shared time.
An earlier display time setting carries over as the shared value, and reminders use the shared value unless set separately.
Working, reviewing and waiting for confirmation are shown while the state lasts. The time for an end result is fixed when the task ends,
and the time for other notifications when they actually start showing; a timer already running is not changed by a settings change.
An automatic expiry does not mark a notification as read.
Opening a notification's details marks it as read. Notifications received while snoozed can be reviewed in the history and are not
replayed all at once after the snooze. The session history of project events (20 status changes, 50 needs-attention items) and 50 general notifications is not restored after a restart.

`Preview on pet` runs from the customization card at the top of the Bubbles page. In the assistant edition, the
`Snooze notifications` card normally offers only 15, 30 and 60 minutes, and while snoozed shows only the time left and
`Resume now`. While snoozed, all bubbles, including project progress and completion cards, are
hidden, and general notices and reminders received in the meantime are not shown later. Tasks still in progress appear when
bubbles return. While bubble notifications are off, a new snooze cannot be chosen.
The Pet only edition offers only bubble customization and Preview on pet.

The 2026-09-05 review build confirmed that clicking a title opened the exact conversation in Codex Windows x64 26.901.5003.0.
In the latest integrated source, the user confirmed manually that the intended conversation opened.
For unverified versions or failed navigation, the app falls back to `Open Codex` or connection guidance.
If only Codex opens, it is not treated as having opened that conversation.
Reminders currently offer only receiving, display preparation and preview; they are not yet connected to your calendar system.

## Usage

On the `Usage` page in the settings window, you can see daily token activity provided by the server, the remaining percentage for each limit,
reset times and the number of available usage resets. Choosing tokens in today's hourly view shows differences observed in this Windows user's Codex JSONL logs, which can include activity from several accounts. Choosing limits shows only the App Server usage differences observed for the currently confirmed account. Neither is an official hourly statistic, and hours without observations are left empty. Local limit samples are not added to account limits.

### Usage widget

The Usage page shows only the tools in use. Tools are turned on and off in `Connections & diagnostics`.
Remaining limits on Overview and Home show the two tools in separate areas, with the reserve limit as the last card in the Codex group.

The usage widget beside the pet shows the remaining limits of Codex, Claude Code and Antigravity together.
A tool that is off or has never received a value takes no space. With all enabled tools off,
the widget is hidden. Its appearance settings are in `Customize → Widget`.
The preview at the top of that page is drawn the same way as the widget beside the pet and reflects changes immediately.
Clicking `Sample values`, or having no limits yet, shows sample values, and for `Compact` you can also see how it looks on hover.

- **Widget layout**: choose `Rings` (default), `Bars` or `Compact`. Compact expands on hover to show reset times and the other limits.
- **Reset display**: `Time left` (default) shows text like `Resets in 4h 12m`, and `Reset time` shows text like `Resets 12:39 PM`. A reset on another day adds the date, as in `Resets Thu 11/6 9:00 AM`. Times follow the current Windows time zone. The reset time in limit alerts uses the same style.
- **Main limit**: choose whichever of the 5-hour and weekly limits has less left (automatic), 5 hours or Weekly; this applies to every tool. Other limits are shown in small text like `Weekly · 98% left`, and once that limit drops below 30% its reset time shows too (always, when the compact layout is expanded). Less than 30% left uses the caution color, and less than 10% the low color.
  `Details` next to it lets you pick the main limit separately for Codex, Claude Code and Antigravity (for example `Gemini Model (5-hour limit)` or `Claude · GPT (Weekly limit)`) and check which limits automatic mode compares (`Auto targets`). Limits not seen yet can be chosen in advance and are marked `Not seen yet`. When the tools differ, the main choice shows `Custom`; `Reset content` returns all of them to automatic.
- **Show task status**: shows each tool's working and needs-attention counts, with needs attention first when present. In Compact, both tools have status dots in the same position: gray when there are no tasks to show, the working color while working, and the attention color when something needs attention. Hovering shows the counts or `No tasks to show`, so you can check task status even without limit information. A gray dot does not guarantee a working connection or an actual idle state. Turning this setting off hides both the status dots and the task status text.
- **Show today's activity** (off by default): draws today's hourly tokens as small bars. Codex values are observed in this device's logs, so hours without observations are shown as faint short bars; Claude Code adds up the tokens of finished turns from conversation transcripts. `Today's activity hours` narrows the hours shown.
- **Color**: by default it follows the app theme (light or dark); choose `Custom background color` to set the background color (when the background material is `Solid`). In the color window, moving up or down in the square changes brightness, and moving left or right changes intensity. The text color adapts to the background's brightness. When `Background opacity` is below 100%, secondary text is darkened to the body text color so it stays readable over the desktop, and below 60% the text gets an outline. A light card made semi-transparent over a dark desktop looks gray; in that case, a dark app theme or a higher background opacity looks better.
- **Background material**: choose `Solid` (default) or `Acrylic`. Solid draws a single card color, with transparency set by `Background opacity`. Acrylic is a Windows 11 glass effect that blurs what is behind the widget, so the card does not look muddy over a dark desktop. It follows the app theme (light or dark), so custom color and background opacity are not used with Acrylic. If you turn off Windows transparency effects or use high contrast, it switches to Solid within a minute. The settings preview shows the color over a dark background instead of the actual glass effect.
- **Size**: adjust from 70% to 130% in 10% steps.

If a value has not been updated for more than 15 minutes, the numbers and rings or bars turn gray and show how many minutes old the value is. Claude Code values only turn gray, without the age, because they are normally hours old between terminal sessions. Codex limits are checked every 5 minutes, every minute while Codex is working, and once more 5 seconds after a task finishes or fails. Lowering the background opacity does not make the text transparent. Connection failures, sign-in required and loading are shown as short text instead of numbers. Claude Code limits update only while you use Claude Code in a terminal; until then, the widget shows `Limits in terminal`. If the reset time has passed with no new value, the widget shows an estimated value marked `(estimated)`, such as `5h 100% (estimated)`. For the large number, the mark is placed beside the limit name.

Clicking the widget opens `Usage` in the settings window. At first the widget moves with the pet, but dragging its background pins it in place, and the position is restored after a restart. From `Usage widget` in the pet's right-click menu, you can show the widget, change its layout, show task status or today's activity, or choose `Move back beside pet`. Widget settings from earlier versions are moved to the new settings once, on the first start.

Tokens in the widget and in small chart tooltips are abbreviated to units such as `950`, `1.2K`, `4.1M`, `1.2B` and `1.2T`.
There is at most one decimal place, and `.0` is omitted. A value that would round to
`1000K` is shown as `1M`. In the settings window's figure cards, task tables and detailed chart tooltips,
you can see the exact full token count with thousands separators. When the remaining percentage or tokens could not be observed,
the app distinguishes this from an actual 0 and shows that it is waiting for observations or collecting a baseline.

Device tokens can include local activity from several accounts and are not added to account limits. Account history and device observation history are deleted with their own buttons. Device history is limited to 8 days or 20,000 rows per table; older records are excluded from totals but can be viewed separately.

On Codex's `Overview`, expand `Limit details and account statistics` to see each limit window's remaining percentage, reset time and available resets, the plan and credits, and account statistics such as total account tokens, peak daily tokens and active-day streaks. When the server provides a window's duration, it is labeled like `5-hour limit`; limits that do not exist are not invented from the plan name alone. Hourly and daily tokens and changes in remaining limits are shown separately in the `Trends` charts below; tokens and limit percentages, which use different units, are never added together or converted. If you have usage reset credits, click the `N usage reset credits` badge to see each credit's expiry date, days left and the date it was granted, soonest expiry first. It is view-only and never uses a credit. If details are not available yet, they appear after the next limit refresh.

The status line at the top shows `Updated <time>` for each tool that is on (time only for today), followed by the account and plan for Codex. If the account name or status text is truncated in a narrow window, hover over it to read the full text. Connection errors, stale caches, partial updates and history-related notices are shown in a separate banner.

The `Usage` page has **Overview / History / Settings** tabs. Collection for each tool is turned on and off with `Codex enabled`, `Claude Code enabled` and `Antigravity enabled` in `Connections & diagnostics`; with all of them off, limits are not checked and `Refresh` is unavailable.

- **Overview**: remaining limit cards in separate Codex, Claude Code and Antigravity areas (`Healthy` at 30% or more left, `Caution` at 10% or more, `Low` below that), today's device activity and the `Trends` charts. Claude Code and Antigravity limit cards show when they were last observed and are marked `Stale value` after more than 15 minutes. Antigravity shows cards per model group (`Gemini Model`, `Gemini 4 Argon`, `Gemini 4 Carbon`, `Claude · GPT`, `Claude`, `GPT`) from Antigravity CLI `statusLine`. Claude Code limits update only while you use Claude Code in a terminal, so usage while you were inactive, or on the web or the desktop app, is not reflected. If the reset time has passed with no new value, the card shows 100% left marked as estimated, and the 5-hour limit says `Starts fresh the next time you use it` (the 5-hour window starts at your next use).

`Today's device activity` shows one column per connected tool with the `Tokens` counted on this PC today and the `Limit decrease` (percentage points). The decrease is based on the limit the widget emphasizes for Codex and on the 5-hour limit for Claude Code and Antigravity, with the limit's name under the value. With two or more tools connected, a `Total` column appears; since each tool has different limits, it adds only tokens and shows `—` for the decrease.

In `Trends`, choose `Codex | Claude Code | Antigravity` to the right of the heading and the chart type inside the card. Tools that are not in use are left out of the limits on Home and Usage and out of the tool choice in `Trends` and `History`; with only one tool on, that tool is shown without a choice (tools not chosen during installation start off). To see a tool again, turn it on in `Connections & diagnostics`. Summary numbers sit above each chart, and hovering over a bar or line shows the exact value. If there are no observations or the tool is off, a message is shown instead of an empty chart.

| Chart | Bars | Line | Summary |
|---|---|---|---|
| Today's tokens | Tokens per hour (the current hour is darker) | A faint gray area behind the bars = the average for the same hour on days with records in the last 7 days (your usual pattern). Hours without observations are left blank, and it is not drawn with fewer than 3 days of records | Today's total, compared with usual (up to the current hour), busiest hour |
| Today's limits | None | Remaining limit percentage (0–100%). Vertical dotted lines are resets; a faint dotted line runs from the last observation to now (when more than 5 minutes have passed). A legend below the chart tells `Remaining`, `Since last observed` and `Reset` apart. Choose `5 hours / Weekly` on the chart; Codex follows the Codex limit the widget emphasizes | Remaining limit now, limit used today (percentage points; the first value after a reset is used only as a baseline), number of resets |
| Daily tokens | Tokens per day (today is darker) | 7-day moving average (thin line, when at least 4 of the 7 days have records) | Period total, daily average, busiest day. The period is 7, 14 or 30 days |

The data range differs by tool.

- **Codex**: today's tokens are based on this PC's Codex logs, and hours without observations are shown faintly at the bottom. Daily tokens are the server-provided values for the whole account (including other PCs). Limits are the main limits, excluding the reserve limit.
- **Claude Code & Antigravity**: both today's and daily tokens are based on this PC's conversation transcripts, counting the tokens of each finished turn at the time it finished. Limits are observed while you use Claude Code in a terminal or Antigravity CLI, so there may be gaps. Antigravity's limit chart uses the Gemini model group limit.
- **History**: choose `Codex | Claude Code | Antigravity`. Projects are listed on the left and the selected project's conversations on the right. Projects are sorted by newest or name (Codex also supports a custom order), and conversations by most recently completed or by tokens. Sorting applies as soon as you choose it, and a search applies with `Enter` or `Search`. Clicking a conversation opens its task list, and clicking a task row expands details such as tokens, estimated credits and model. Move through the list with `Previous 100` and `Next 100`. Claude Code and Antigravity tasks collect per-turn tokens from conversation transcript files (with Antigravity also reading workspace folders from its summary DB), including work done while the app was off, within 90 days. To the right of the tool choice are that tool's history source and `Clear history`. With Codex chosen it clears the current account's task history; with Claude Code or Antigravity chosen it clears that tool's task history saved on this device (the original transcript and summary DB files are not touched). With Codex chosen, `Clear device observations` sits next to it and clears this PC's Codex observations after a confirmation.
- **Settings**: usage notifications and daily usage summaries per tool. `Codex daily usage summary` (whole account), `Claude Code daily usage summary (this PC)` and `Antigravity daily usage summary (this PC)` (tokens counted on this PC) appear only for connected tools. When on, after the `Summary time` (default 18:00) a bubble such as `<tool> today's tokens N · N% more/less than the 7-day average` appears once a day, when that tool finishes work and today's tokens have grown. A new tool's switch follows the Codex setting until you change it. Widget settings moved to `Customize → Widget`.

Per-task Codex tokens are calculated from this device's Codex logs by matching the start and completion of the same task and the difference in cumulative values. When a log is split into several files, the boundary with the previous file is verified too. **Partial measurement** means the task's total tokens were confirmed but some items, such as input, output or model, are missing. A confirmed zero is shown as `0` and an unknown value as `—`; unmeasurable records are excluded from usage rankings. Account-wide usage is never divided among tasks.

Existing unmeasurable records are checked again when the app starts, when a new task completes and on refresh. Once checked, the details show the reason, such as no linked log, unconfirmed start or completion, unconfirmed token baseline or a decreasing cumulative value. Per-task credits and USD cannot be confirmed from the logs and are shown as unmeasurable. Switching accounts, signing out or clearing history cancels earlier recovery results so they are not applied late.

Even with the background opacity at 0% and the card invisible, you can drag the widget's empty background area to move it.

## Customization

### Pet and display settings

In `Customize → Pet`, set the pet, its size, gaze range, idle activities, walking, always-on-top and the items below.
The last pet and its screen position are restored on the next start. If the saved monitor is gone, the pet moves to a safe position on the main screen.

- **Pet opacity**: 50–100% (in 5% steps, default 100%). Values below 50% are blocked because the pet becomes hard to find on the desktop.
- **Pet animation speed**: 50–200% (in 10% steps, default 100%). Changes how fast actions such as idle and working move, for every pet. Idle actions like waving also take longer or shorter so they move the same number of times. Look transitions, auto movement speed and the wait between idle actions stay the same.
- **Ground shadow** (off by default): draws a faint shadow under the pet's feet.
- **Fade in and out** (on by default): the pet fades gradually when hidden and shown again. With `Reduce motion` on in `App settings`, it appears and disappears instantly.
- **Show current activity below pet**: the caption below the pet shows the working tools (Codex, Claude Code) with colored dots. It follows the app theme colors.
- **Appearance** (pets with several looks, `Behavior` tab): with `Automatic`, the pet changes to another look at each `Automatic change interval` in the `Automatic order` while it rests facing forward. Choosing one look keeps it and turns automatic changes off.

The pet's original sprite cell is `192×208px`. A display width of `112px` is the default,
`192px` the original size, `224px` the standard maximum and `352px` the extended maximum.
`80–224px` are standard sizes and `256–352px` are extended sizes for large screens.
The preview on the settings card does not reproduce the chosen size 1:1; it shows the pet's basic pose sharply, excluding transparent margins.
Check the actual display size at the bottom of the card and in the size controls.

### Importing pets

`Customize → Pet → Import pet` accepts three kinds of input. It is available in the Pet only edition too.

- **File or folder:** choose a PNG/WebP downloaded from a web pet tool, a pet ZIP, or a pet folder containing `pet.json`.
- **Install command:** paste an install command copied from CodexPetDB or Pets Codex (for example, `npx codexpetdb install <name>`) and
  click **Download**. The command is never run; the app reads only the pet ID and downloads directly from that service, so Node.js or a separate CLI
  is not needed. This is the only time it connects to the internet ([Privacy and storage](privacy-and-storage.en.md#network-and-installer)).
  You can **Cancel** a download and start it again right away.
- **Pets installed in Codex:** choose a pet from `pets` in your Codex user folder (`CODEX_HOME` or `~/.codex`) to copy it. The original is not changed.

In the import window, check the name and previews of the nine actions, then click **Add** to register the pet.
Switch to it with **Use this pet**; adding it alone keeps your current pet. Supported information in the package, such as description, author, size and bubble decorations,
is imported too, and you are told before registration about anything that is not imported. Supported features and limits follow the [pet package format](pet-package-format.en.md).

Still PNG/WebP images up to 20 MiB in the V1 (1536×1872) or V2 (1536×2288) layout are accepted, and the transparent background and
required frames are checked. A file selection expires after 10 minutes; if you see an expiry notice, choose the file again.
The same image reuses the existing pet and keeps its name and settings. A different image with the same name is
registered as a separate pet. Clicking **Use this pet** on a hidden existing pet shows it in the list again.
A web tool's name, description and bubble decorations are not restored from an image file alone; importing a ZIP, folder or install command brings them along.

Registered pets are stored independently in `%LOCALAPPDATA%\WatchedKettle\pets`, so they keep working after you delete the original download,
and they remain in the list after a restart. The app does not connect to web accounts, sync or upload.
As before, you can also copy a complete pet folder to this location and refresh the list to add it.
Folders that are missing required files or are still being copied are skipped.

Settings, custom pets and history from `%LOCALAPPDATA%\CodexDesktopPets`, used under the former name (Codex Desktop Pets),
are moved to the new folder automatically on the first start.

### Bubble design

Select `Edit bubble design` under `Customize → Bubbles` to open the bubble editor for the current pet. The editor opens as a spacious workspace with a canvas and the editing sections on the right. The bottom Apply and Cancel actions stay visible.
Changes are kept only when you select `Apply`, and the pet's bubbles change right away.

- **Preview**: switch between `Short notification`, `Long message` and `Project card`, and fit the image or zoom up to 400% with the wheel. It is drawn the same way as real bubbles.
  The tab rail on the right (`Background`, `Border and shape`, `Decorations` and so on) opens that section’s editing panel; select the open section again or `Collapse panel` to fold it. At 960px or wider the panel starts open, and below 960px it starts folded and opens over the canvas. Crossing below 960px folds the panel automatically; growing the window does not reopen it. Pan with Space+left drag or the middle button.
  With the canvas focused, Ctrl++/− zooms and Ctrl+0 fits the image. Escape cancels the active gesture, folds the editing panel, then clears selection or closes the editor with the usual unsaved-changes confirmation.
  Zoom and pan do not change the saved design or add undo steps.
  `Undo` and `Redo` (Ctrl+Z, Ctrl+Y) step through your changes. `Pet's default design` goes back to the design the pet ships with,
  and `Reload saved values` to the design you last applied.
- **Presets**: cream, sage, graphite, sky, paper note and pop change only colors, shapes and layout.
  Your images, decoration layers, the pet's character frame and any inner line, halo or text spacing you set stay as they are.
- **Background**: set the bubble color, gradient (vertical, horizontal or by angle) and fill strength. Put a built-in pattern (polka dots, gingham, diagonal
  stripes, hearts, stars, flowers, waves, grid) or one of your photos in `Background image`, and choose `Fill`, `Fit whole photo`, `Stretch`, `Tile` or
  `Place freely`. A freely placed image can be dragged on the preview and resized from its corners. You can also blur the image and add a
  `Readability overlay` of the bubble color so text stays readable.
- **Border and shape**: set the border color and width, its style (standard line, double line, accent line), a border image stretched in nine slices instead
  of the drawn border, the bubble shape and corner radius, the tail, and the shadow and glow. With a double line, `Set the inner line` sets the
  inner line's color and opacity, and `Set the halo` draws a band around the body (color, opacity, width, vertical offset, spread).
  When they are off, the pet frame's values (or the defaults) are used.
- **Decorations**: add up to 24 layers of images and built-in ornaments (cat ears, wings, horns, stars, ribbon, dot and more). Drag them on the
  preview, resize from the corners and turn them with the handle on top (Shift resizes freely and turns in 15° steps, Alt turns off snapping,
  arrow keys nudge by 1px). Each layer can sit in front of or behind the body and has an anchor, opacity, tint, horizontal and vertical flips
  and horizontal or vertical repeat; layers can be duplicated, mirrored, hidden and locked. Image files dropped or pasted on the preview become layers too.
- **Pet frame**: pets with a character frame draw it as well. Press a pet frame decoration on the preview or in the layer list and the frame
  becomes your own decoration layers at that moment, ready to move and edit. Pack updates no longer change the copied decorations; if you leave
  them alone, the pet frame keeps following the pack. `Pet's default design` or Undo brings the pet frame back.
- **Text & layout**: set the text color, bold and alignment, the source label style, the minimum and maximum width and side spacing, and the
  card alignment of stacked cards. `Set text spacing` changes the spacing above, below and to the left of the text inside the body.
- **My themes**: name and save the current design (up to 64) to load it from any pet's editor. A design saved on another pet takes the current
  pet's character frame. `Share as file` saves the design and the images it uses as one ZIP file, and `Load file` adds that file's images to
  My images and loads the design. `Export for a pet package` creates `bubble-theme.json` and `bubble/` images for a pet package, leaving out
  and naming what a package can't carry (background photos, border images, built-in ornament layers).
- **My images**: imported images are kept in `My images` and can be used with every pet. Importing the same picture again or saving the same
  design again adds no copy. `Open folder` opens the image folder, and `Delete this image` first names the pets and saved designs that use it.
  Adding or deleting images takes effect immediately and is not undone when you cancel design changes.
- Images can be PNG, WebP or JPEG (20 MB or less). On import, the orientation is corrected, the image is reduced to fit within 1024px and
  saved again, and metadata such as the photo's location is not kept.

## Notification history and connections

The `Notification history` page in the settings window is where you can review notifications that passed by as bubbles and the task events of the current run.
From the top, it shows `Unread notifications` and `Recent activity` grouped by date.

- `Unread notifications` shows up to 5 items, and the rest expand with `Show N more`. Clicking a notification opens its details and
  marks it as read. `Mark all as read` marks all remaining notifications as read and also dismisses notification bubbles that were waiting.
- `Recent activity` can be filtered by `Notifications` (assistant notices), `Needs attention` (permission requests, needs attention and failures), `Status changes` (working, reviewing and so on)
  and `Completed`; only categories that actually have entries are shown as buttons. Needs-attention entries are kept separately, up to 50, so many status changes do not push them out. Only rows with a destination show `›`.
- Notifications, events and completions are kept only for the current run. Per-task token history is on `Usage`, and active conversations are on `Home`.
- Clearing the assistant notification history is in the `…` menu to the right of `Recent activity`.

### Connections and diagnostics tools

`Connections & diagnostics` in the settings window shows `Codex`, `Claude Code` and `Antigravity` in the same layout. For each tool,
below a heading with its source-colored dot, come the current connection state, the enable switch and `Connection checks`. A tool that is off shows only its switch.
The connection state is connected (green), disconnected (gray), needs attention (warning) or settings unreadable (error),
and buttons such as `Connect hooks` or `Repair connection` appear on the status card only when something needs fixing. Turning a tool on and off is done with its switch.
For all three tools, `Connection checks` starts with `Installation → Managed hooks → Last event received`; it then shows
hook trust and task log monitoring for Codex, and limits received and rejection/interruption detection for Claude Code and Antigravity.
The last error, local history storage and reminders are under `App status` below. Repair review for the tools that are on,
diagnostic ZIP export and the raw status are in `Advanced tools`. Every change shows what will change first and is applied only
when you click `Apply changes`.

The `Codex enabled` switch turns this app's Codex hooks and Codex usage on and off together.
Review the changes in the review window before applying; canceling leaves everything as it was. Other Codex hooks and feature settings, and Claude Code, are not changed.

Turning on `Claude Code enabled` adds only this app's hooks to the Claude Code user settings
(`~/.claude/settings.json`, or that folder under `CLAUDE_CONFIG_DIR` if set). Turning it off
restores only those hooks and this app's status line. Other settings and hooks are left alone, and the file is backed up in the same folder before any change.
Claude Code sessions that are already open must be restarted for the change to apply. The CLI and the VS Code extension both use the same
settings. Permission rejections and interrupted responses clear the working display within a few seconds; for sessions whose signals stop for other reasons,
the display is cleared after `Working status timeout` (default 10 minutes) or `Waiting status timeout` (default 30 minutes) in `Details`.
While a tool is running, the `Waiting status timeout` applies, and while a subagent is working, the parent conversation also stays working.
Claude Code's waiting state is a permission request, so it is shown as `Permission requested`. Claude Code sends no signal when you approve,
so this display stays until the approved tool finishes.

Turning on Claude Code's `Collect Claude Code limits` (turned on together with `Claude Code enabled`) receives the 5-hour and weekly limits through the status line. If you had no
status line of your own, the app shows a default two-line status line, and in `Status line items` under `Details` you can choose the items to show (pet connection, IDE, model, context, 5-hour limit, Weekly limit),
their lines and order, color emphasis and the 5-hour reset time. Limits update only from Claude Code running in a terminal;
for using it from VS Code, see `How to use it in a terminal` in the same place. Support by tool and launch environment is described in
[Claude Code support](support-claude-code.en.md).

`Fetch Antigravity limits` receives per-model-group limits through the `statusLine` of the Antigravity CLI (`agy`), so they update right away while you use the CLI in a terminal. From 0.15.14, when `agy` is installed on this PC, the app also fetches your remaining limits with `agy usage --json` (it only reads limits; it does not start a conversation or use quota) while you work only in the Antigravity app or editor. It fetches on the `Automatic limit refresh interval` in `Details` (5 minutes by default, `Off` or 1–30 minutes), 5 seconds after an Antigravity task ends, and when you refresh the Usage page; when off, limits update only while you use the CLI in a terminal. The app looks for `agy` on PATH and in the official install folder (`%LOCALAPPDATA%\agy\bin`), and it must be signed in with a Google account. The `Antigravity CLI (agy)` item in the checklist shows whether it was found. If a check fails before any limits have arrived, the limits card tells you to check your sign-in and network connection. `How to use it in a terminal` in the same place explains opening the CLI from VS Code with a shortcut (`Ctrl+Alt+'`) and `agy` commands such as continuing, listing conversations, and choosing the model and effort.

Snooze notifications is in `Customize → Bubbles`. Reminders are only ready to be received and displayed and are not yet connected to an external calendar system.

## Troubleshooting

### Task status does not appear

Check that you installed the `Pet + assistant` edition and that the tool's switch is on in `Connections & diagnostics`.
For Claude Code, restart sessions that were open before connecting and run a new task.
Follow the guidance in the Installation, Managed hooks and Last event received results of `Connection checks`.
Even if Codex is not detected, the pet works normally.

### Claude Code limits do not appear

Check that both `Claude Code enabled` and `Collect Claude Code limits` are on in `Connections & diagnostics`.
You must use Claude Code in a terminal with a supported claude.ai Pro or Max subscription, and limits update after the first response.
The VS Code extension panel alone does not update them. See [Claude Code limits](support-claude-code.en.md#limits).

### I can't click the pet

If clicking or dragging the pet clicks the window behind it instead, the pet is locked. Clear `Lock pet` in the tray menu,
press your `Pet lock shortcut`, or turn off `Lock pet` in `Customize → Pet → Behavior` in the settings window.
The usage widget is unlocked the same way (`Lock widget`). See [Locking the pet and widget](#locking-the-pet-and-widget) for details.

### The pet or its status looks wrong

- If a saved pet is damaged, the next working pet takes its place.
- If no pet can be read, you can try again or choose another folder in the recovery window.
- Leftover task status can be reset from the tray.
- Do not use development builds in `dist/` as your everyday installation.

For installation warnings, see [Installation and launch](#installation-and-launch); if the pet stays after you close the settings window, see [Quitting the app](#quitting-the-app);
for how data is handled during updates and uninstallation, see [Updates](#updates) and [Uninstalling and data](#uninstalling-and-data).
When reporting a problem, follow [Security and privacy](../SECURITY.en.md) and include the app and Windows versions and the steps to reproduce.

### Usage history says it is lost when the app closes

If a newer version of the app has already moved the history DB to a newer format, an older version does not open that DB and keeps usage history in memory only. Updating the app to the latest version saves history again. The reason it could not be opened is recorded in the diagnostic log.

## Limitations

The conversation discovery, candidate analysis, task queue and automatic execution of earlier versions are neither shown nor started in any edition.
Task data that was already saved is kept as it is.

### Pet double-click action

In both editions, choose `Customize → Pet → Behavior → Double-click action`. The default is the settings home,
and every choice keeps the wave. The setting is kept when you switch characters or restart the app.
If you update from an earlier version, the settings home becomes the default instead of the former fixed Open Codex action.

`Open Codex` keeps the conversation you were viewing and restores and activates the frontmost Codex window; if there is no window,
it starts the registered app. It does not create a new conversation or automatically select the most recently active one.
If it fails, the settings home opens with an error message, and your choice is kept. `Wave only` opens no window.
`Open VS Code` restores and activates the frontmost VS Code window. Open
panels and terminals are left as they are, and no new conversation is created. If there is no VS Code window, it starts VS Code,
and VS Code restores your previous workspace. Only the official VS Code release is supported; if it fails, the settings home opens with an error message.
`Open Claude Code` brings forward or starts the Claude desktop app. It does not create a conversation or go to a particular one, and opens the settings home with an error message if it fails.
`Open Antigravity` brings forward the registered Antigravity app window or starts it, and opens the settings home with an error message if it fails.

# Design note (read before changing how Claude usage is fetched)

The tracker needs three things:
1. **The numbers.** Claude usage is the same across claude.ai, the desktop app and Claude Code, so it doesn't matter where it's read from.
2. **Permission to read them.** Claude's server answers only a signed-in caller.
3. **A display.** The taskbar numbers and widget in this app.

The key fact: the browser keeps the claude.ai login and refuses to share it with outside programs. Only extensions inside the browser may use it. Signing out and in again doesn't change that. Opening claude.ai in the default browser from the app also doesn't give the app the login.

So the work is split:
1. **browser-helper (extension)** handles number 2. It fetches `https://claude.ai/api/organizations` and `/api/organizations/{uuid}/usage` with the existing login, every 5 minutes and whenever a claude.ai page loads, then POSTs the result to `http://127.0.0.1:47231/claude`.
2. **tracker.py (app)** handles number 3. It runs a small receiver (stdlib http.server) on 127.0.0.1:47231 that accepts posts only when the Origin header starts with chrome-extension:// or extension://, so web pages can't post fake numbers. It saves the latest post to %LOCALAPPDATA%\AI Usage Tracker\claude-bridge.json. Each refresh reads that file. Data older than 20 minutes is shown as an error ("is your browser open?"), not as current numbers.
3. **Codex** doesn't need this: the Codex CLI keeps its own login on disk, and the app asks it through `codex app-server` (account/rateLimits/read).

Approaches already tried and dropped (don't retry them):
1. A separate Edge profile or Playwright sign-in window: works, but it has no password autofill and forces a second sign-in.
2. Opening claude.ai in the default browser and then trying to read the usage from the app: always fails, because the app can't use the browser's login.
3. Reading the browser's cookie files: off-limits (encrypted and protected; it would mean extracting credentials).

Possible later option: if Claude Code is installed, its saved login could be used the same way Codex's is, with no browser needed. Not built.

# AI Usage Tracker
By [Daniel Tan](https://www.linkedin.com/in/workwithdaniel/)

A lightweight Windows app that shows your Claude and Codex subscription usage (% used) as coloured numbers on the taskbar (near the clock) and/or in a small floating widget.

It has two parts:
1. **The app** (tracker.py) shows the numbers and reads Codex usage from the Codex program on your PC.
2. **The browser helper** (browser-helper folder) is a tiny Chrome/Edge extension. It reads your Claude usage using the claude.ai login your browser already has, and passes the numbers to the app on your computer only. You don't sign in to anything new.

Why two parts: your browser keeps your claude.ai login locked away from outside programs (to protect your accounts). Only extensions inside the browser may use it. See DESIGN.md.

## Screenshots

**Floating widget**

![Floating widget](widget.png)

**Control panel**

![Control panel with account address redacted](control-panel.png)

## Install
1. Install Python 3 from [python.org](https://www.python.org/downloads/windows/) (tick "Add Python to PATH").
2. Open Command Prompt and run `python -m pip install pywin32`.
3. Copy this folder to your computer.
4. Double-click **Launch.cmd**. The app starts in the taskbar near the clock. (Launching it again opens the control panel.)
5. Install the browser helper (only needed for Claude):
   1. In Chrome open `chrome://extensions`, or in Edge open `edge://extensions`.
   2. Turn on **Developer mode**.
   3. Click **Load unpacked** and choose the **browser-helper** folder inside this folder.
   4. Make sure you're signed in to claude.ai in that browser.
6. Optional: in the control panel, tick **Start with Windows**.

Codex usage needs the official [Codex CLI](https://developers.openai.com/codex/cli/) installed and signed in. Codex doesn't need the browser helper.

## Add your Claude account
In the control panel's Accounts tab, click **Sign in** under Claude and give it a name (e.g. Personal). Claude opens in your normal browser; if you're already signed in, there's nothing to do. Click **Done**. If your login has several Claude organisations (e.g. personal and team), click the account again to choose which one. Add one account per organisation you want to show.

## Daily use
1. The helper updates every 5 minutes while your browser is open (minimised is fine; no Claude tab needed). Opening claude.ai also updates it straight away.
2. If the browser is closed for more than 20 minutes, Claude shows "No update for N min: is your browser open?" instead of old numbers. It recovers by itself when the browser opens.
3. If you sign out of claude.ai, the app shows "Not signed in to claude.ai in this browser" until you sign in again.

## Configure the displays
Open **Displays & appearance** in the control panel:
1. Turn the floating widget and the taskbar numbers on or off independently.
2. Tick which account measurements (5-hour, weekly) show on each display. Each has its own text colour.
3. Set the widget font size, taskbar font size, refresh interval (default 5 minutes) and always-on-top, then click Apply.
4. Drag the widget anywhere, including to another monitor. Click X to close it; the app keeps running.
5. The system tray uses real Windows notification-area icons: one compact, single-row icon containing the short label (C5, CW, O5 or OW) and its coloured number for each selected measurement. Click the icon to open the control panel; right-click for show/hide widget, refresh or exit. Windows allocates and controls the icon positions, so the display never covers running-app buttons. If Windows hides or reorders an icon, click the up arrow near the clock and drag the icons into the visible tray and preferred order.

## Usage history
In **Usage details**, select an account and switch between **Today**, **7 days**, and **30 days**. Today connects recorded quota percentages through the day, with dashed drops at observed resets, breaks for missing data, and estimated observed consumption over the last hour, last 3 hours and today (percentage points). Hover over the chart to see recorded times and percentages. An asterisk marks partial coverage; gaps are excluded from the estimate. The other views show the highest observed 5-hour and weekly quota percentages on each calendar day. Missing readings are blank, not zero; daily peaks are not actual token or daily consumption totals. Current usage and reset times remain above the history views.

History starts with the first successful reading after this update. The tracker saves successful readings from its existing refresh cycle: displayed accounts, and all configured accounts while the control panel is open. Claude observations are deduplicated using the browser helper's observation timestamp. History is stored privately in a lightweight local SQLite file (usage-history.sqlite3 under %LOCALAPPDATA%/AI Usage Tracker), retaining the latest 30 calendar days. No extra background process, cloud database, or new dependency is required. The floating widget keeps the current percentages and offers Current, Today, 7 days and 30 days buttons. Today shows a small time-series chart; the longer views show daily peaks. The system tray uses one compact icon per selected measurement; hover over it for current usage and peak quota percentages for today, 7 days and 30 days. A dash means no recorded data.

## Privacy
1. The app never sees or stores your Claude password or login. The helper reads only usage figures.
2. The helper talks to claude.ai and to the app at 127.0.0.1 (this computer). Nothing is sent anywhere else, and there is no telemetry.
3. The app's receiver listens only on this computer and only accepts posts from browser extensions.
4. Your settings and latest figures live in %LOCALAPPDATA%\AI Usage Tracker. Don't share that folder; share only this source folder.
5. The helper uses claude.ai's internal usage address (the same one the claude.ai settings page uses). If Anthropic changes it, the helper will need an update.

## Troubleshooting
1. "No data from browser helper yet": the helper isn't installed, or the browser hasn't run it yet. Open claude.ai once.
2. Port error on start: another program uses port 47231. Close it, or change BRIDGE_PORT in tracker.py and APP in browser-helper/background.js to the same new number.
3. A dash means unavailable, not zero. Codex figures are Codex quotas, not ChatGPT chat limits.

## Tests
`python -B tracker.py --self-test` checks parsing. `python -B tracker.py --test-codex` checks live Codex usage. `python -B tracker.py --demo` shows sample numbers.

Reference code inspected: [ai-usage-extension](https://github.com/cupcakedev/ai-usage-extension) (Claude usage address) and [Win-CodexBar](https://github.com/hefangnan/Win-CodexBar). No reference code was installed; everything here is written independently.

// AI Usage Tracker - browser helper.
// Uses the browser's existing claude.ai login (cookies are attached automatically
// because of the claude.ai host permission). It reads usage only, and sends it to
// the tracker app on THIS computer (127.0.0.1). Nothing is sent anywhere else.

const APP = "http://127.0.0.1:47231/claude";
const EVERY_MINUTES = 5;
let lastRun = 0;

async function getJson(url) {
  const r = await fetch(url, { credentials: "include", headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error("claude.ai returned HTTP " + r.status);
  return r.json();
}

async function run() {
  if (Date.now() - lastRun < 30000) return; // avoid double runs
  lastRun = Date.now();
  const payload = { orgs: [], error: "" };
  try {
    const orgs = await getJson("https://claude.ai/api/organizations");
    if (!Array.isArray(orgs)) throw new Error("Not signed in to claude.ai in this browser");
    for (const o of orgs) {
      if (!o || !o.uuid) continue;
      if ((o.capabilities || []).includes("api")) continue; // API-only orgs have no subscription usage
      try {
        const usage = await getJson("https://claude.ai/api/organizations/" + o.uuid + "/usage");
        payload.orgs.push({ uuid: o.uuid, name: o.name || o.uuid, usage });
      } catch (e) { /* skip orgs without usage */ }
    }
    if (!payload.orgs.length) payload.error = "No Claude subscription found for this browser login";
  } catch (e) {
    const m = String(e.message || e);
    payload.error = (m.includes("401") || m.includes("403")) ? "Not signed in to claude.ai in this browser" : m;
  }
  try {
    await fetch(APP, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  } catch (e) { /* tracker app not running; try again next time */ }
}

chrome.alarms.create("refresh", { periodInMinutes: EVERY_MINUTES });
chrome.alarms.onAlarm.addListener(run);
chrome.runtime.onStartup.addListener(run);
chrome.runtime.onInstalled.addListener(run);
// When you open or sign in to claude.ai, refresh straight away.
chrome.tabs.onUpdated.addListener((id, info, tab) => {
  if (info.status === "complete" && tab.url && tab.url.startsWith("https://claude.ai/")) run();
});

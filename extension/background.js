// Reports audible tabs to the local tomp3 watcher.
//
// chrome.tabs.query({audible: true}) is the whole point of this extension:
// the browser knows exactly which tab is making noise, so the watcher no
// longer has to guess by matching a media title against tab titles.
//
// Scoped to YouTube, where the tab URL always identifies the video. The
// `precise` hook below exists for single-page apps, where playback is
// decoupled from navigation and the URL stays at the site root - it has no
// producer today, and is kept as the seam for widening scope later.

const PORT = 8899;                    // must match the watcher's --bridge-port
const ENDPOINT = `http://127.0.0.1:${PORT}/report`;

const HEARTBEAT = 'tomp3-heartbeat';
const DEBOUNCE_MS = 250;

// tabId -> {url, site}. Unused while scope is YouTube-only; a content script
// for a single-page app would populate it via a 'tomp3:precise' message.
const precise = new Map();

let debounceTimer = null;
let quietFailures = 0;

async function collect() {
  const tabs = await chrome.tabs.query({ audible: true });
  return tabs.map((t) => {
    const p = precise.get(t.id);
    return {
      id: t.id,
      url: t.url || '',
      title: t.title || '',
      audible: !!t.audible,
      muted: !!(t.mutedInfo && t.mutedInfo.muted),
      active: !!t.active,
      precise: (p && p.url) || '',
      site: (p && p.site) || '',
    };
  });
}

// Which browser this copy is installed in. The watcher needs it because
// SMTC names the browser that is playing, and this extension can only ever
// see one browser's tabs - without the check, Chrome's audible tab happily
// answers for audio coming out of Firefox.
function browserFamily() {
  const ua = navigator.userAgent || '';
  if (/Firefox\//.test(ua)) return 'firefox';
  if (/Edg\//.test(ua)) return 'edge';
  if (/OPR\//.test(ua)) return 'opera';
  return 'chromium';          // Chrome, Brave, Vivaldi - indistinguishable here
}

async function report() {
  let tabs;
  try {
    tabs = await collect();
  } catch (err) {
    return; // tabs API unavailable during teardown
  }

  try {
    await fetch(ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ v: 1, browser: browserFamily(), tabs }),
    });
    if (quietFailures > 0) {
      console.log(`tomp3: reconnected to watcher on :${PORT}`);
      quietFailures = 0;
    }
  } catch (err) {
    // The watcher simply may not be running. Say so once, then stay quiet
    // rather than filling the console every heartbeat.
    if (quietFailures === 0) {
      console.log(`tomp3: no watcher on :${PORT} - will keep trying quietly`);
    }
    quietFailures += 1;
  }
}

function scheduleReport() {
  // Tab events fire in bursts (title, favicon, status all update separately);
  // coalesce them so one navigation is one POST.
  if (debounceTimer) clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    report();
  }, DEBOUNCE_MS);
}

// --- events that change what is playing ------------------------------------
chrome.tabs.onUpdated.addListener((_id, changeInfo) => {
  if ('audible' in changeInfo || 'url' in changeInfo ||
      'title' in changeInfo || 'mutedInfo' in changeInfo) {
    scheduleReport();
  }
});
chrome.tabs.onRemoved.addListener((tabId) => {
  precise.delete(tabId);
  scheduleReport();
});
chrome.tabs.onActivated.addListener(scheduleReport);

// --- messages from content scripts -----------------------------------------
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !sender.tab) return;

  // keepalive.js pings from any page that is actually playing something.
  // Receiving it is the point: it wakes this worker, so the watcher hears
  // from us within seconds instead of waiting on the 30s alarm.
  if (msg.type === 'tomp3:ping') {
    scheduleReport();
    sendResponse({ ok: true });
    return true;
  }

  if (msg.type !== 'tomp3:precise') return;
  const tabId = sender.tab.id;
  if (msg.url) {
    precise.set(tabId, { url: msg.url, site: msg.site || '' });
  } else {
    precise.delete(tabId);
  }
  scheduleReport();
  sendResponse({ ok: true });
  return true;
});

// --- heartbeat -------------------------------------------------------------
// An MV3 service worker sleeps when idle, so steady playback generates no
// events and the watcher would see the report go stale. An alarm wakes us;
// 30s is the shortest period Chrome honours.
// Creating an alarm that already exists RESETS its timer. Since this file
// re-runs on every worker wake, an unconditional create means each wake
// pushes the heartbeat another 30s out - in a busy browser it can be
// starved forever. Only create it if it is not already scheduled.
chrome.alarms.get(HEARTBEAT, (existing) => {
  if (!existing) chrome.alarms.create(HEARTBEAT, { periodInMinutes: 0.5 });
});
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === HEARTBEAT) report();
});

// Supplementary faster tick. Timers do not survive worker termination, so
// this is a bonus rather than a guarantee: while the worker happens to be
// alive - which is most of the time during active playback, since tab
// events keep waking it - the watcher sees changes within seconds instead
// of up to half a minute. The alarm above is what makes it eventually
// correct; this is what makes it feel immediate.
setInterval(report, 5000);

chrome.runtime.onStartup.addListener(report);
chrome.runtime.onInstalled.addListener(report);
report();

// Keeps the service worker awake while this page is actually playing media.
//
// An MV3 service worker sleeps after ~30s idle. That is fine for
// correctness - a tab event wakes it - but it means a watcher started
// mid-track can wait for the 30s alarm before it hears anything at all.
// A content script is not subject to worker termination, so a page that is
// genuinely playing something can nudge the worker on a short cycle.
//
// Scoped to YouTube only. It could match every site - the worker would then
// stay warm wherever you played anything - but injecting a script into every
// page you visit is a steep price for attach latency on sites this tool is
// not aimed at. Other sites still resolve; their worker just wakes on tab
// events alone, which is slower to attach but not wrong.
//
// Deliberately minimal: this reads only whether media elements are playing
// and sends a bare ping. No page content, URL, or title is transmitted from
// here - the background worker already gets all of that from chrome.tabs.

const PING_MS = 5000;

function isPlaying() {
  try {
    if (navigator.mediaSession &&
        navigator.mediaSession.playbackState === 'playing') {
      return true;
    }
  } catch (err) {
    // mediaSession unavailable; fall through to the element check.
  }
  for (const el of document.querySelectorAll('audio, video')) {
    if (!el.paused && !el.ended && el.currentTime > 0) return true;
  }
  return false;
}

setInterval(() => {
  if (!isPlaying()) return;
  try {
    chrome.runtime.sendMessage({ type: 'tomp3:ping' });
  } catch (err) {
    // Extension reloaded out from under the page; next tick retries.
  }
}, PING_MS);

# tomp3

Detects what is playing on this PC and works out whether it could be
captured. A desktop cat shows the answer.

```bash
.venv/Scripts/python pet.py
```

Phase 1 was the headless watcher, built to answer one question before any
sprite got drawn — *can we reliably turn "audio is playing" into "a URL
yt-dlp will accept"?* The answer turned out to be yes, and the Findings
section below is the record of what it cost. `watch.py` is still there and
is still the right tool for debugging.

Nothing here downloads anything yet.

## The pet

```bash
.venv/Scripts/python pet.py --scale 3
```

A frameless, always-on-top cat that sits above the taskbar, wanders a bit,
and reacts to what the watcher finds:

| Cat | Means |
|---|---|
| curled up asleep | nothing playing |
| sitting, tail swaying | something playing, not capturable |
| ears up, eyes wide | the current track resolved to a downloadable URL |
| trotting | wandering, or carrying something (reserved for downloads) |

**It remembers.** Where you dragged it, which cat, the format and quality —
in `~/.tomp3-pet.json`, written atomically so a crash cannot truncate it. A
saved position is clamped back on screen at startup, in case a monitor went
away.

**The bubble** is a rounded, tailed speech bubble drawn on a canvas rather
than a Label, because a rectangle floating over the desktop reads as an
error dialog. It splits into sections — what was saved, what is playing,
what you can do — and deliberately shows neither URLs nor raw verdicts:
that detail is `watch.py`'s job. A problem is explained in plain words
("this tab is playing a preview, not the page it's on"), never as
`MISMATCH`.

Light and dark palettes follow the Windows app theme, re-read every few
seconds so switching themes takes effect without a restart. `devshot.py`
screenshots the bubble in both modes for when you want to look at it rather
than assert on it.

Left-click a **perked-up** cat and it grabs the track — a progress strip
appears under it, tracking real bytes, and the cat trots off carrying
something. Left-click any other time just says what it can see. Right-click
for format, MP3 quality, the download folder, and Quit. Drag it anywhere.

Audio lands in `~/Music/tomp3` by default (`--out` to change it), as MP3 at
192kbps (right-click → Format → keep original to skip the re-encode, which
is strictly better quality since YouTube serves Opus).

```bash
.venv/Scripts/python pet.py --cat siamese --out D:/music
```

**It remembers what it already has.** Grabbed tracks go into an index next
to the audio (`.tomp3-library.jsonl`), keyed on the canonical URL. Play a
track you already own and the cat stays sitting and says so, rather than
offering it back — which otherwise reads as the download having failed.
Right-click → *Grab again* overrides. The index is checked against disk on
every lookup, so deleting the file makes the track grabbable again; the
index is a cache, the folder is the truth.

Downloads run on their own thread, so neither the animation nor the watcher
waits on the network. yt-dlp is driven as a **library rather than a
subprocess** — a subprocess only offers parseable stdout, whereas progress
hooks hand back real byte counts on every chunk, which is what lets the
progress strip mean something. `noplaylist` is forced on: it is the second
lock on the same door as `canonicalize()`, because a YouTube mix URL fed to
yt-dlp expands into the entire radio.

**Sprites.** Ships with a procedurally drawn cat — composed from shapes on a
32×32 grid, so a frame is a function of tail sway, ear angle, blink and leg
phase rather than hand-placed pixels. Run `python -m tomp3.sprites` to print
every frame as text, which is much the fastest way to check whether a pose
reads.

To use a real sprite pack instead, drop frames at
`assets/cat/<state>/*.png` (or `.gif`) — states are `sleep`, `idle`,
`alert`, `walk`, `busy`. Tk 8.6 reads PNG and GIF natively, so no image
library is needed. Anything found there wins over the drawn cat. Note the
pack must have **hard-edged** alpha: transparency here is colour-key, so
soft or anti-aliased edges will fringe. Pixel art is fine by construction.

**Threading.** Tk owns the main thread and must never block, but a
resolution can take the better part of a second. The watcher runs its
asyncio loop on a worker thread and posts results through a queue that Tk
drains on its own timer. No Tk object is ever touched off the main thread.

## Run it

```bash
.venv/Scripts/python watch.py
```

| Flag | Does |
|---|---|
| *(none)* | Follow along; prints a block each time the track changes |
| `--once` | One snapshot, then exit |
| `--probe` | Dump every browser window and tab UIA can see, then exit |
| `--json` | One JSON object per line — this is what the pet will consume |
| `--all` | Include paused sessions, not just playing ones |
| `--no-resolve` | Skip URL resolution (SMTC only, instant) |
| `--interval N` | Poll seconds, default 1.0 |
| `--budget N` | Max seconds per UIA walk, default 2.5 |

Setup from scratch:

```bash
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
```

## The browser extension

Optional, but strictly better than the fallback when installed. Load it once:

1. Open `brave://extensions` (or `chrome://extensions`)
2. Turn on **Developer mode**
3. **Load unpacked** → pick the `extension/` folder
4. Start `watch.py` — it prints `bridge listening on 127.0.0.1:8899`

Check it took with `curl http://127.0.0.1:8899/health`; `connected` flips to
true once the extension has reported.

**What it fixes.** `chrome.tabs.query({audible: true})` is the browser
stating as fact which tab is making noise, so title matching disappears
entirely for the common case — and with it a whole class of wrong-tab bugs.
It also drops resolution from ~350–950 ms of tree walking to about a
millisecond, and sidesteps the lazy-accessibility problem completely.

**Scope: YouTube.** The tab URL always identifies a YouTube video, so the
generic path is all that is needed. Everything else still resolves — the
extension reports *every* audible tab regardless of site, which is what
keeps disambiguation honest — it just gets no site-specific help.

**Single-page apps are the known gap.** Where playback is decoupled from
navigation (play from a feed and the URL stays at the site root), no amount
of tab inspection recovers the track, because the page genuinely never
navigated. Those report `TOO_COARSE`. Closing it for a given site needs a
content script that reads that site's player DOM and posts a
`tomp3:precise` message; `background.js` and `bridge.py` already carry that
hook end to end, tested in `test_bridge.py`, with no producer wired up.

**Resolution order.** Extension first, UI Automation second. Everything
still works with the extension uninstalled — it just falls back.

### Design notes

*Why HTTP and not native messaging.* Native messaging needs a host manifest
plus a registry key under `HKCU\Software\...\NativeMessagingHosts`, and the
manifest has to name the extension ID, which you only learn after loading
it. A loopback POST needs none of that.

*Why an Origin check and no token.* The endpoint binds to 127.0.0.1, and
every request must carry a `chrome-extension://` Origin. Browsers set Origin
themselves and page JavaScript cannot forge it, so a malicious page can
reach the port but cannot post fake tabs. A local process could — but
anything already running locally has better options than lying to a media
watcher. That reasoning is what buys zero setup friction; a shared token
would have meant a copy-paste step on every install.

*When the extension attaches.* Not necessarily at watcher startup. With the
browser silent the MV3 service worker is asleep and will not report for up
to 30 s — but `chrome.tabs.onUpdated` fires the moment a tab turns audible,
which wakes it instantly. So it attaches exactly when the answer starts
mattering. The watcher only blocks waiting for it when something is already
playing at startup; otherwise it says `extension attaches when playback
starts` and logs the transition when it happens.

Restarting the watcher *mid-track* is the awkward case: the track is already
audible, so no tab event is pending to wake the worker. Pausing and
unpausing forces one. `keepalive.js` exists to close that gap.

*Why `keepalive.js` is scoped to YouTube.* Content scripts are not subject
to service-worker termination, so a page that is genuinely playing can nudge
the worker every 5 s and keep reports flowing. Knowing whether *this* page is
playing means running on that page, so matching every site would mean
injecting into every page you visit — too steep a price for attach latency on
sites this tool is not aimed at. Scoped to YouTube, other sites still resolve
normally; their worker just wakes on tab events alone, which is slower to
attach but not wrong. Widen the `matches` array to trade privacy for latency.

It is minimal regardless: it reads only whether media elements are playing
and sends a bare ping — no page content, URL, or title. Everything the
watcher consumes comes from `chrome.tabs` in the background worker.

*Why the `tabs` permission stays.* It looks like the next thing to narrow,
and narrowing it would be a mistake. Without it, `tab.url` and `tab.title`
come back empty for non-YouTube tabs — so the extension could not see that
another tab was also audible, would report the single YouTube tab it *can*
see, and the resolver's "only audible tab" shortcut would attribute the
YouTube URL to whatever else was actually playing. That is precisely the
wrong-track bug this project already fixed once. Seeing every audible tab is
what makes deferring to UIA on ambiguity possible.

*Alarms reset when re-created.* `chrome.alarms.create` with an existing name
restarts that alarm's timer. Since the worker re-runs `background.js` on
every wake, an unconditional create meant each wake pushed the heartbeat
another 30 s out and it could be starved indefinitely. It is now created
only via `chrome.alarms.get` when absent.

*Why the staleness window is 90 seconds.* An MV3 service worker is killed
after ~30 s idle and only wakes on events, and `chrome.alarms` will not go
below a 30 s period. Steady playback generates no tab events, so the
guaranteed heartbeat is 30 s and the window has to clear it. A 5 s
`setInterval` runs alongside as a best-effort nicety — timers do not survive
worker termination, so the alarm is what makes it eventually correct and the
interval is what makes it feel immediate.

## Verdicts

| Verdict | Meaning |
|---|---|
| `DOWNLOADABLE` | Browser tab resolved to a URL yt-dlp has an extractor for |
| `LOCAL` | Local player — the file is already on disk, so this is an ffmpeg convert |
| `DRM` | Protected stream. Metadata only; capture is not on the table |
| `NO_URL` | Browser is playing but no tab URL could be read |
| `TOO_COARSE` | Right tab found, but its URL is the site root, not the track |
| `MISMATCH` | The tab is playing something other than the page it is on |
| `UNSUPPORTED` | URL found, but no yt-dlp extractor claims it |
| `UNKNOWN` | Playing, but the app isn't recognised |

## Findings from building it

Everything below was measured on this machine, not assumed.

**SMTC works and is the right API.** Title, artist, album, duration, cover-art
presence and per-app identity all come through with no hooking. Confirmed
against a live session.

**`PLAYING` is enum value 4, not 5.** `PAUSED` is 5. Getting these backwards
makes every playing track report as paused, and it fails silently. The code
reads the enum's `.name` rather than its ordinal for exactly this reason.

**Position is a snapshot, not a clock.** SMTC's `position` only updates when
the app pushes one — it can sit frozen for many seconds. `TimelineProperties`
carries `last_updated_time`, so `NowPlaying.live_position` extrapolates from
that stamp while playing. Use it; the raw `position` will look stuck.

**`Chrome_WidgetWin_1` is not browser-specific.** Every Electron app answers
to it — on this machine Claude and Docker Desktop both did. Browser windows
are filtered against a process allowlist (`KNOWN_BROWSERS`).

**Chromium builds its accessibility tree lazily.** This is the big one. The
first walk finds zero tab Documents; the walk itself is what triggers the
build, and it lands a beat later. Hence `resolve.prime()` at startup and a
single retry inside `open_tabs()`. Without priming, the first track of every
session fails to resolve.

Related: the documented `WM_GETOBJECT` trick for forcing this **does not
work** on current Chromium — Brave exposed zero `Chrome_RenderWidgetHostHWND`
children because the renderer is windowless now. Walking the tree is the
only reliable trigger.

**The address bar works against a cold tree.** It's native browser chrome
rather than web content, so it's readable immediately. That's why it stays
as a fallback even though it only ever sees the active tab.

**Non-ASCII titles were silently unresolvable.** The original normalizer used
`[^a-z0-9]`, which erases Cyrillic, CJK, Arabic and Greek to an empty string —
so every non-English track failed to match its tab. Now folds with NFKD and
filters on `str.isalnum()`. Covered by `test_match.py`.

**The Windows console is cp1252.** Printing a Mongolian, Japanese or
emoji-bearing title raises `UnicodeEncodeError` and kills the watcher
mid-poll. `watch.py` reconfigures stdout/stderr to UTF-8 on import.

**A YouTube autoplay mix would have downloaded the whole radio.** Playing a
track from a mix gives a URL carrying `&list=RD...&start_radio=1`, which
matches yt-dlp's *playlist* extractor (`youtube:tab`) rather than the
single-video one. Handing that straight to yt-dlp means one click producing
dozens of files. `canonicalize()` strips playlist and tracking params from
single-video URLs — and deliberately leaves a genuine `/playlist?list=X`
page alone, since stripping `list` there would break the URL outright.

**Single-page apps decouple playback from navigation.** Playing from the
SoundCloud feed sets the tab title to the track but leaves the URL at
`https://soundcloud.com/`. The tab match is correct; the URL is simply too
coarse to download. That is a different failure from an unsupported site,
so it reports as `TOO_COARSE` rather than `UNSUPPORTED`. **This is the case
that justifies a browser extension** — no amount of UIA cleverness recovers
a URL the page never navigated to.

**Browsers report wildly varied app ids.** Brave shows up as
`Brave.G77M5NHOGJ5OQQ2KDWLQ57QMVU`, Firefox as the hex AUMID
`308046B0AF4A39CB`, Chrome as plain `chrome.exe`. Matching a known browser
name *inside* the id (longest first, so `opera_gx` beats `opera`) is what
makes the process filter engage; without it every resolution falls back to
walking every browser window.

**The address-bar fallback reported the wrong track as DOWNLOADABLE.** The
worst bug found. It returned whatever URL sat in the omnibox if yt-dlp
accepted it, with nothing tying that URL to the audio — so a SoundCloud
track playing in a background tab was confidently reported as the YouTube
video in the active one. The omnibox only ever shows the *active* tab; the
window title is the only evidence available that it relates to what is
playing, and it is now checked. A third strategy, "any open tab yt-dlp would
accept", was deleted outright for the same reason: it guessed. Covered by
`test_resolve.py`.

**A YouTube hover preview reported the wrong track as DOWNLOADABLE.** Hover
a sidebar thumbnail and YouTube plays that video inline without navigating,
so SMTC reports the preview while the tab URL still points at the page you
are on — title says one artist, URL says another. The extension's
"only audible tab" shortcut skipped title matching entirely, reasoning that
one audible tab is unambiguous. It is: it identifies the right *tab*, but
not what that tab is playing. A positive title conflict now vetoes it
(`MISMATCH`). Note that vetoing needs `titles_conflict()`, not
`not titles_match()` — the latter is also true when a title is too short to
judge, which would veto ordinary resolutions.

The general rule this project follows: **reporting nothing beats reporting
the wrong track confidently**, because the caller acts on the answer.

**yt-dlp refuses DRM sites by name.** There's a `KnownDRM` extractor whose
whole job is to match Spotify/Netflix/Tidal URLs and decline them. A hit is
a real answer, not a downloadable one — `Resolution.refused` distinguishes
the two so a background Spotify tab never becomes a fallback target.

## Cost

A resolution costs roughly 350–950 ms of UIA walking. That is far too slow
to run every poll tick, so resolution only fires when the track or its play
state actually changes. In the widget this belongs on a worker thread —
a 900 ms stall would visibly hitch the animation.

## Tests

```bash
.venv/Scripts/python test_match.py
```

Title matching across Latin, Cyrillic, CJK, Korean, accented and
emoji-bearing titles, plus the pairs that must *not* match. A false match
means capturing the wrong track, which is worse than reporting nothing, so
the matcher is deliberately biased toward missing.

```bash
.venv/Scripts/python test_urls.py
```

Canonicalisation and coarseness, built from URLs actually hit during
testing rather than invented ones.

```bash
.venv/Scripts/python test_resolve.py
```

Which resolution strategy wins, with the UIA layer stubbed. Guards the
wrong-track regression above: an unrelated URL in the omnibox must resolve
to nothing rather than to itself.

```bash
.venv/Scripts/python test_bridge.py
```

Bridge endpoint and bridge-backed resolution, with no browser needed — it
posts the exact JSON the extension sends. Covers the origin check, muted
tabs, two-audible-tab disambiguation, deferring to UIA when ambiguous, and
the SoundCloud case going from `TOO_COARSE` to `DOWNLOADABLE`.

```bash
.venv/Scripts/python check_resolve.py
```

Diagnostic: runs the full resolution path against whatever tabs are really
open right now.

## Layout

| File | Holds |
|---|---|
| `pet.py` | The cat: Tk window, state machine, worker thread. `--selftest` checks the frozen build |
| `package.py` | Builds the frozen app and zips it for someone with nothing installed |
| `tomp3/updater.py` | Keeps yt-dlp current in a frozen build, where pip cannot reach |
| `tomp3/tracker.py` | Decides when a verdict is worth resolving again |
| `tomp3/settings.py` | Preferences that outlive a run |
| `tomp3/theme.py` | Light/dark palettes following the Windows theme |
| `tomp3/bubble.py` | The speech bubble: rounded, dotted, sectioned |
| `tomp3/sprites.py` | Procedural pixel cat, and the loader for a real sprite pack |
| `watch.py` | CLI, verdict logic, output formatting |
| `tomp3/smtc.py` | SMTC polling → `NowPlaying` |
| `tomp3/sources.py` | App id → `Kind` (browser / local / drm / unknown) |
| `tomp3/resolve.py` | Resolution: extension first, then UIA. Canonicalisation, title matching, yt-dlp extractor check |
| `tomp3/bridge.py` | Loopback endpoint the extension reports audible tabs to |
| `extension/manifest.json` | MV3 manifest; permissions and content-script match patterns |
| `extension/background.js` | Service worker: watches audible tabs, POSTs to the bridge |
| `extension/keepalive.js` | Content script on YouTube; keeps the worker awake while playing |

## Not done here

Downloading. Phase 1 is detection only — `watch.py` never fetches anything,
and the yt-dlp extractor check is pure local regex matching with no network
call.

DRM-protected sources are metadata-only by design. The intended path there
is a wishlist file feeding a library-gap report, not a capture.

"""URL canonicalisation and coarseness, incl. the real cases seen in testing."""
import sys

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
from tomp3.resolve import canonicalize, is_site_root, ytdlp_extractor  # noqa: E402

# (input, expected output, expected extractor)
CASES = [
    # The real YouTube autoplay-mix URL: must reduce to a single video, and
    # the extractor must flip from the playlist one to the single-video one.
    ("https://www.youtube.com/watch?v=Y9KC7uhMY9s&list=RDY9KC7uhMY9s&start_radio=1",
     "https://www.youtube.com/watch?v=Y9KC7uhMY9s", "youtube"),
    # Already clean - leave alone.
    ("https://www.youtube.com/watch?v=Y9KC7uhMY9s",
     "https://www.youtube.com/watch?v=Y9KC7uhMY9s", "youtube"),
    # Timestamp and tracking params go; a capture means the whole track.
    ("https://www.youtube.com/watch?v=abc12345678&t=90&si=xyz",
     "https://www.youtube.com/watch?v=abc12345678", "youtube"),
    # Short form keeps its shape, loses the mix.
    ("https://youtu.be/abc12345678?list=RDabc12345678",
     "https://youtu.be/abc12345678", "youtube"),
    # A genuine playlist page has no v param - stripping list would break it.
    ("https://www.youtube.com/playlist?list=PLtest123",
     "https://www.youtube.com/playlist?list=PLtest123", "youtube:tab"),
    # music.youtube.com behaves the same as the main site, and yt-dlp hands
    # it to the plain youtube extractor (youtube:music is search URLs only).
    ("https://music.youtube.com/watch?v=abc12345678&list=RDAMVMabc",
     "https://music.youtube.com/watch?v=abc12345678", "youtube"),
    # Non-YouTube URLs are never rewritten.
    ("https://soundcloud.com/artist/some-track",
     "https://soundcloud.com/artist/some-track", "soundcloud"),
]

fails = 0
print("--- canonicalize ---")
for src, want_url, want_ex in CASES:
    got_url, note = canonicalize(src)
    got_ex = ytdlp_extractor(got_url)
    ok = got_url == want_url and got_ex == want_ex
    if not ok:
        fails += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {src[:62]}")
    if not ok:
        print(f"        got  {got_url}  [{got_ex}]")
        print(f"        want {want_url}  [{want_ex}]")
    elif note:
        print(f"        -> {got_url}  [{got_ex}]")

# The real SoundCloud case: right tab, useless URL.
ROOTS = [
    ("https://soundcloud.com/", True),
    ("https://soundcloud.com", True),
    ("https://www.youtube.com/", True),
    ("https://soundcloud.com/artist/track", False),
    ("https://www.youtube.com/watch?v=abc12345678", False),
    ("https://soundcloud.com/discover", False),
]
print("\n--- is_site_root ---")
for url, want in ROOTS:
    got = is_site_root(url)
    if got != want:
        fails += 1
    print(f"  {'ok  ' if got == want else 'FAIL'} {str(got):<5} want={want:<5} {url}")

# Collection pages name more than the one track playing. Grabbing one pulls
# a whole channel from a single click.
from tomp3.resolve import Resolution  # noqa: E402

COARSE = [
    ("https://soundcloud.com/kaiwachi", True),          # artist page
    ("https://www.youtube.com/@someartist", True),      # channel
    ("https://www.youtube.com/channel/UCabc", True),
    ("https://www.youtube.com/playlist?list=PLtest123", True),
    ("https://soundcloud.com/", True),                  # bare root
    # ...but a real single track must still go through
    ("https://www.youtube.com/watch?v=abc12345678", False),
    ("https://youtu.be/abc12345678", False),
    ("https://soundcloud.com/kaiwachi/summer-love", False),
]
print("\n--- collection pages are too coarse ---")
for url, want in COARSE:
    r = Resolution(url, "test", ytdlp_extractor(url), 1)
    got = r.too_coarse
    if got != want:
        fails += 1
    print(f"  {'ok  ' if got == want else 'FAIL'} coarse={str(got):<5} "
          f"want={str(want):<5} [{ytdlp_extractor(url)}] {url}")

# yt-dlp ships three extractors whose only job is to refuse a URL.
REFUSED = [
    ("https://open.spotify.com/track/abc", True),
    ("https://suno.com/song/abc", True),        # KnownLiability
    ("https://www.udio.com/songs/abc", True),
    ("https://www.youtube.com/watch?v=abc12345678", False),
]
print("\n--- yt-dlp's refusing extractors ---")
for url, want in REFUSED:
    r = Resolution(url, "test", ytdlp_extractor(url), 1)
    got = r.refused
    if got != want:
        fails += 1
    print(f"  {'ok  ' if got == want else 'FAIL'} refused={str(got):<5} "
          f"want={str(want):<5} [{ytdlp_extractor(url)}] {url}")

total = len(CASES) + len(ROOTS) + len(COARSE) + len(REFUSED)
print(f"\n{total - fails}/{total} passed")
sys.exit(1 if fails else 0)

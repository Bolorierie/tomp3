"""titles_match across scripts, including pairs that must NOT match."""
import sys

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
from tomp3.resolve import titles_match, _norm  # noqa: E402

CASES = [
    # (smtc title, tab title, should_match)
    ("Some Song Name", "Some Song Name - YouTube", True),
    ("монгол бичиг", "монгол бичиг - Google Search", True),
    ("Улаанбаатар шөнө", "Улаанбаатар шөнө - YouTube", True),
    ("夜に駆ける", "夜に駆ける - YouTube", True),
    ("아이유 팔레트", "아이유 팔레트 - YouTube", True),
    ("Björk - Hyperballad", "Bjork Hyperballad - YouTube", True),
    ("Café del Mar", "Cafe del Mar — YouTube", True),
    ("Знаешь ли ты", "Знаешь ли ты - YouTube", True),
    ("Song 🎵 Title", "Song Title - YouTube", True),
    # must not match
    ("Some Song Name", "Gmail - Inbox (42)", False),
    ("монгол бичиг", "Docker Desktop", False),
    ("ab", "ab - YouTube", False),
    ("Track One", "Track Two - YouTube", False),
    ("", "Anything - YouTube", False),
]

fails = 0
for smtc, tab, want in CASES:
    got = titles_match(smtc, tab)
    ok = "ok  " if got == want else "FAIL"
    if got != want:
        fails += 1
    print(f"  {ok} {str(got):<5} want={str(want):<5} {smtc!r} vs {tab!r}")
    if got != want:
        print(f"        norm: {_norm(smtc)!r} / {_norm(tab)!r}")

print(f"\n{len(CASES) - fails}/{len(CASES)} passed")
sys.exit(1 if fails else 0)

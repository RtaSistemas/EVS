"""
Comparison of titles of games: the name of a cover against the descriptions of the DAT.

A cover on the incorrect game is worse than no cover. Thus:

- `keys`: a title of the DAT is valid in full, and also without the subtitle ("Metal Slug - Super
  Vehicle-001" → "Metal Slug") and by the other name ("Samurai Shodown / Samurai Spirits").
- `canonical`: "Street Fighter 2" and "Street Fighter II" are the same; "The Simpsons" and
  "Simpsons, The" also.
- `could_be_same`: in a close match, a typing error passes; one more number or word does not ("KOF
  98" is never 97; "Final Fight 2" is never the first one).
- `picture_name`: the end that LaunchBox ("-01") and Skraper ("-image") add does not count.
- `full_key`: the full description, with the version, as libretro writes it in the name.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

_ROMAN = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
    "ix": "9", "x": "10", "xi": "11", "xii": "12", "xiii": "13",
}  # fmt: skip
# Words that can be there or not and do not change the game.
_FILLER = frozenset({"a", "an", "n", "of", "vs", "versus"})
# Minimum similarity between two words for one to be the other with a typing error.
_SAME_WORD = 0.75

# Versions that are not the game itself: they get the title only if there is no other.
_UNOFFICIAL = re.compile(r"\b(hack|hb|homebrew|bootleg|demo|prototype)\b", re.IGNORECASE)

# LaunchBox: "Title-01", "Title.<guid>-01". Only up to 09: "Galaga-88" is a title.
_NUMBERED = re.compile(r"(?:\.[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})?-0\d$", re.IGNORECASE)
# Skraper and others: "sf2-marquee". The type is the name of the folder of ES-DE ("": any of them).
_KINDS = {
    "image": "", "thumb": "", "thumbnail": "",
    "cover": "covers", "boxart": "covers", "boxfront": "covers", "box2dfront": "covers",
    "boxback": "backcovers", "box2dback": "backcovers", "box3d": "3dboxes",
    "marquee": "marquees", "wheel": "marquees", "logo": "marquees",
    "screenshot": "screenshots", "snap": "screenshots",
    "titlescreen": "titlescreens", "titleshot": "titlescreens",
    "fanart": "fanart", "mix": "miximages", "miximage": "miximages",
}  # fmt: skip
MEDIA_KINDS = frozenset(k for k in _KINDS.values() if k)


def picture_name(stem: str) -> tuple[str, str]:
    """(name of the game, type of the picture or "") from a name that a scraper gave."""
    base, _, ending = stem.rpartition("-")
    if base and ending.lower() in _KINDS:
        return base, _KINDS[ending.lower()]
    return _NUMBERED.sub("", stem) or stem, ""


def full_key(text: str) -> str:
    """
    The full description, with the version, only with letters and digits.

    'Arkanoid (D&L bootleg)' and 'Arkanoid (D_L bootleg)' → 'arkanoiddlbootleg'
    """
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("ASCII")
    return re.sub(r"[^a-z0-9+]", "", text.lower())


def file_key(text: str) -> str:
    """The description as a file name (libretro: _ in the place of what Windows does not accept)."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", text).lower()


def normalize_string(text: str) -> str:
    """
    Normalize a title for a comparison without uppercase and without region tags.

    'Street Fighter II (USA) [Rev B]' → 'street fighter ii'
    """
    if not text:
        return ""
    text = re.sub(r"\s*[\(\[].*?[\)\]]", "", text)
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("ASCII")
    text = text.lower().replace("&", " and ").replace("+", " plus ").replace("_", " ")
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def canonical(text: str) -> str:
    """The normalized title, without "the" and "and", with Roman numerals as digits."""
    words = (w for w in normalize_string(text).split() if w not in {"the", "and"})
    return " ".join(_ROMAN.get(w, w) for w in words)


def variants(description: str) -> tuple[list[str], list[str]]:
    """(full titles, titles without the subtitle) of a description of the DAT, in canonical form."""
    plain = re.sub(r"\s*[\(\[].*?[\)\]]", "", description)
    whole = [canonical(plain)]
    short = []
    names = re.split(r"\s+/\s+", plain)
    for name in names:
        if len(names) > 1:
            whole.append(canonical(name))
        short.append(canonical(re.split(r":\s|\s-\s", name, maxsplit=1)[0]))
    full = [t for t in dict.fromkeys(whole) if t]
    return full, [t for t in dict.fromkeys(short) if t and t not in full]


def is_unofficial(description: str) -> bool:
    """Hack, homebrew, bootleg, demo, or prototype."""
    return _UNOFFICIAL.search(description) is not None


def could_be_same(a: str, b: str) -> bool:
    """Can two similar canonical titles be the same game, written with an error?"""
    if sorted(re.findall(r"\d+", a)) != sorted(re.findall(r"\d+", b)):
        return False
    left = [w for w in a.split() if w not in _FILLER]
    right = [w for w in b.split() if w not in _FILLER]
    for word in list(left):
        if word in right:
            left.remove(word)
            right.remove(word)
    if len(left) != len(right):
        return False
    for word in left:
        # The first letter does not change: "F-Zero" is not "Zero", and "Skyblazer" is not "Blazer".
        close = difflib.get_close_matches(word, right, n=1, cutoff=_SAME_WORD)
        if not close or close[0][0] != word[0]:
            return False
        right.remove(close[0])
    return True

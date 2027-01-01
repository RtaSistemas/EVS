"""
Comparação de títulos de jogos: o nome de uma capa contra as descrições do DAT.

Uma capa no jogo errado é pior que nenhuma. Por isso:

- `keys`: um título do DAT vale por inteiro e também sem o subtítulo ("Metal Slug - Super
  Vehicle-001" → "Metal Slug") e pelo outro nome ("Samurai Shodown / Samurai Spirits").
- `canonical`: "Street Fighter 2" e "Street Fighter II" são o mesmo; "The Simpsons" e
  "Simpsons, The" também.
- `could_be_same`: no aproximado, erro de digitação passa; número ou palavra a mais, não
  ("KOF 98" nunca é o 97; "Final Fight 2" nunca é o primeiro).
- `picture_name`: o final que o LaunchBox ("-01") e o Skraper ("-image") põem não conta.
- `full_key`: a descrição inteira, com a versão, como o libretro a escreve no nome.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

_ROMAN = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
    "ix": "9", "x": "10", "xi": "11", "xii": "12", "xiii": "13",
}  # fmt: skip
# Palavras que vêm e vão sem mudar o jogo.
_FILLER = frozenset({"a", "an", "n", "of", "vs", "versus"})
# Semelhança mínima entre duas palavras para uma ser a outra com erro de digitação.
_SAME_WORD = 0.75

# Versões que não são o jogo em si: só ficam com o título se não houver outra.
_UNOFFICIAL = re.compile(r"\b(hack|hb|homebrew|bootleg|demo|prototype)\b", re.IGNORECASE)

# LaunchBox: "Título-01", "Título.<guid>-01". Só até 09: "Galaga-88" é um título.
_NUMBERED = re.compile(r"(?:\.[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})?-0\d$", re.IGNORECASE)
# Skraper e outros: "sf2-marquee". O tipo é o nome da pasta do ES-DE ("": serve a qualquer uma).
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
    """(nome do jogo, tipo da imagem ou "") de um nome dado por um scraper."""
    base, _, ending = stem.rpartition("-")
    if base and ending.lower() in _KINDS:
        return base, _KINDS[ending.lower()]
    return _NUMBERED.sub("", stem) or stem, ""


def full_key(text: str) -> str:
    """
    A descrição inteira, com a versão, só com letras e algarismos.

    'Arkanoid (D&L bootleg)' e 'Arkanoid (D_L bootleg)' → 'arkanoiddlbootleg'
    """
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("ASCII")
    return re.sub(r"[^a-z0-9+]", "", text.lower())


def file_key(text: str) -> str:
    """A descrição como nome de arquivo (libretro: _ no lugar do que o Windows não aceita)."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", text).lower()


def normalize_string(text: str) -> str:
    """
    Normaliza título para comparação case-insensitive sem tags regionais.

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
    """O título normalizado, sem "the" nem "and", com números romanos em algarismos."""
    words = (w for w in normalize_string(text).split() if w not in {"the", "and"})
    return " ".join(_ROMAN.get(w, w) for w in words)


def variants(description: str) -> tuple[list[str], list[str]]:
    """(títulos inteiros, títulos sem o subtítulo) de uma descrição do DAT, em forma canônica."""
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
    """Hack, homebrew, bootleg, demo ou protótipo."""
    return _UNOFFICIAL.search(description) is not None


def could_be_same(a: str, b: str) -> bool:
    """Dois títulos canônicos parecidos podem ser o mesmo jogo, escrito com erro?"""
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
        # A primeira letra não muda: "F-Zero" não é "Zero", nem "Skyblazer" é "Blazer".
        close = difflib.get_close_matches(word, right, n=1, cutoff=_SAME_WORD)
        if not close or close[0][0] != word[0]:
            return False
        right.remove(close[0])
    return True

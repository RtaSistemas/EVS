"""
Comparação de títulos de jogos: o nome de uma capa contra as descrições do DAT.

Uma capa no jogo errado é pior que nenhuma. Por isso:

- `keys`: um título do DAT vale por inteiro e também sem o subtítulo ("Metal Slug - Super
  Vehicle-001" → "Metal Slug") e pelo outro nome ("Samurai Shodown / Samurai Spirits").
- `canonical`: "Street Fighter 2" e "Street Fighter II" são o mesmo; "The Simpsons" e
  "Simpsons, The" também.
- `could_be_same`: no aproximado, erro de digitação passa; número ou palavra a mais, não
  ("KOF 98" nunca é o 97; "Final Fight 2" nunca é o primeiro).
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
_FILLER = frozenset({"a", "an", "and", "n", "of", "vs", "versus"})
# Semelhança mínima entre duas palavras para uma ser a outra com erro de digitação.
_SAME_WORD = 0.7

# Versões que não são o jogo em si: só ficam com o título se não houver outra.
_UNOFFICIAL = re.compile(r"\b(hack|hb|homebrew|bootleg|demo|prototype)\b", re.IGNORECASE)


def normalize_string(text: str) -> str:
    """
    Normaliza título para comparação case-insensitive sem tags regionais.

    'Street Fighter II (USA) [Rev B]' → 'street fighter ii'
    """
    if not text:
        return ""
    text = re.sub(r"\s*[\(\[].*?[\)\]]", "", text)
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("ASCII")
    text = text.lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def canonical(text: str) -> str:
    """O título normalizado, sem "the" e com números romanos em algarismos."""
    words = (w for w in normalize_string(text).split() if w != "the")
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
        close = difflib.get_close_matches(word, right, n=1, cutoff=_SAME_WORD)
        if not close:
            return False
        right.remove(close[0])
    return True

"""
Benchmark do casamento aproximado de títulos (EVS-WO-003 T14): difflib × rapidfuzz.

Uso (rapidfuzz só para medir; não é dependência do projeto):

    uv run --with rapidfuzz python scripts/bench_fuzzy.py mame0283.xml [--n 2000]

Calibração: títulos sorteados do próprio DAT (semente fixa), cada um estragado de
um jeito realista (erro de digitação, "II"→"2", sem subtítulo, sem "the",
palavra a mais). O rótulo é o título original. Os dois avaliadores usam o mesmo
pré-filtro por bigramas do DatMaster; só muda a nota.

Mede: acerto (melhor candidato == rótulo), sem resposta, tempo por busca e em
quantos casos os dois escolhem títulos diferentes.
"""

from __future__ import annotations

import argparse
import difflib
import random
import re
import statistics
import time
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.dat_manager import DatMaster

if TYPE_CHECKING:
    from collections.abc import Callable

ROMAN = {"ii": "2", "iii": "3", "iv": "4", "2": "ii", "3": "iii"}


def _typo(words: list[str], rng: random.Random) -> list[str]:
    i = rng.randrange(len(words))
    w = words[i]
    if len(w) > 3:
        j = rng.randrange(1, len(w) - 1)
        w = w[:j] + w[j + 1 :] if rng.random() < 0.5 else w[: j - 1] + w[j] + w[j - 1] + w[j + 1 :]
    return words[:i] + [w] + words[i + 1 :]


def mutate(title: str, rng: random.Random) -> tuple[str, str]:
    """Uma variação realista de nome de arquivo, e o nome da variação."""
    words = title.split()
    options: list[tuple[str, Callable[[], list[str]]]] = [("typo", lambda: _typo(words, rng))]
    if any(w in ROMAN for w in words):
        options.append(("roman", lambda: [ROMAN.get(w, w) for w in words]))
    if words[0] == "the" and len(words) > 2:
        options.append(("no_the", lambda: words[1:]))
    if len(words) >= 5:
        options.append(("no_subtitle", lambda: words[: max(2, len(words) * 2 // 3)]))
    options.append(("extra_word", lambda: [*words, rng.choice(["usa", "rev", "hack", "set"])]))
    name, make = rng.choice(options)
    return " ".join(make()), name


def ratio_difflib(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def ratio_rapidfuzz() -> Callable[[str, str], float]:
    from rapidfuzz import fuzz  # só no benchmark

    return lambda a, b: fuzz.ratio(a, b) / 100.0


def best(
    dm: DatMaster, stem: str, ratio: Callable[[str, str], float], threshold: float
) -> str | None:
    """O mesmo algoritmo do DatMaster.search_scored (passo 3), com a nota trocável."""
    stem_bgs = set(dm._bigrams_of(stem))
    counts: dict[str, int] = {}
    for bg in stem_bgs:
        for t in dm._bigrams.get(bg, ()):
            counts[t] = counts.get(t, 0) + 1
    n = len(stem_bgs)
    rough = [t for t, c in counts.items() if c / (n + len(dm._bigrams_of(t)) - c) >= 0.5]
    scored = [(s, t) for t in rough if (s := ratio(stem, t)) >= threshold]
    return max(scored)[1] if scored else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dat", type=Path)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--threshold", type=float, default=0.80)
    args = ap.parse_args()

    t0 = time.perf_counter()
    dm = DatMaster(args.dat)
    print(f"DAT: {len(dm.title_map)} títulos, carregado em {time.perf_counter() - t0:.1f}s")

    rng = random.Random(20261204)  # noqa: S311 — sorteio reproduzível, não segredo
    titles = sorted(t for t in dm.title_map if len(t) >= 6 and re.search("[a-z]", t))
    cases = []
    for title in rng.sample(titles, args.n):
        query, kind = mutate(title, rng)
        if query != title and query not in dm.title_map:
            cases.append((query, title, kind))
    print(f"Calibração: {len(cases)} casos")

    results = {}
    for name, ratio in (("difflib", ratio_difflib), ("rapidfuzz", ratio_rapidfuzz())):
        picks, times = [], []
        for query, _, _ in cases:
            t = time.perf_counter()
            picks.append(best(dm, query, ratio, args.threshold))
            times.append(time.perf_counter() - t)
        results[name] = picks
        hit = sum(p == c[1] for p, c in zip(picks, cases, strict=True))
        none = sum(p is None for p in picks)
        by_kind: dict[str, list[bool]] = {}
        for p, (_, label, kind) in zip(picks, cases, strict=True):
            by_kind.setdefault(kind, []).append(p == label)
        kinds = ", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in sorted(by_kind.items()))
        print(
            f"{name:9s} acerto {hit}/{len(cases)} ({hit / len(cases):.1%}), sem resposta {none}, "
            f"mediana {statistics.median(times) * 1e3:.2f} ms, total {sum(times):.2f}s | {kinds}"
        )
    # O especialista como ele é feito para ser usado: sem o pré-filtro em Python.
    from rapidfuzz import fuzz, process

    choices = list(dm.title_map)
    picks, times = [], []
    for query, _, _ in cases:
        t = time.perf_counter()
        got = process.extractOne(query, choices, scorer=fuzz.ratio,
                                 score_cutoff=args.threshold * 100)  # fmt: skip
        picks.append(got[0] if got else None)
        times.append(time.perf_counter() - t)
    results["extractOne"] = picks
    hit = sum(p == c[1] for p, c in zip(picks, cases, strict=True))
    print(
        f"extractOne acerto {hit}/{len(cases)} ({hit / len(cases):.1%}), "
        f"sem resposta {sum(p is None for p in picks)}, "
        f"mediana {statistics.median(times) * 1e3:.2f} ms, total {sum(times):.2f}s"
    )
    other = sum(a != b for a, b in zip(results["difflib"], picks, strict=True))
    print(f"extractOne × difflib: {other} escolhas diferentes")
    lost = [
        (c[0], c[1], d, e)
        for c, d, e in zip(cases, results["difflib"], picks, strict=True)
        if d == c[1] and e != c[1]
    ]
    won = sum(
        d != c[1] and e == c[1] for c, d, e in zip(cases, results["difflib"], picks, strict=True)
    )
    print(
        f"  extractOne acerta onde difflib errava: {won}; erra onde difflib acertava: {len(lost)}"
    )
    for q, label, _, e in lost[:15]:
        print(f"    perdeu {q!r}: certo={label!r} extractOne={e!r}")
    diff = [
        (c[0], c[1], a, b)
        for c, a, b in zip(cases, results["difflib"], results["rapidfuzz"], strict=True)
        if a != b
    ]
    print(f"Escolhas diferentes: {len(diff)}")
    for q, label, a, b in diff[:15]:
        print(f"  {q!r}: certo={label!r} difflib={a!r} rapidfuzz={b!r}")


if __name__ == "__main__":
    main()

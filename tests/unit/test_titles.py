"""
Tests of core/titles.py and of the search of DatMaster with titles of FBNeo.

Before (measured in the real DAT, 9,355 games): the cover of KOF 98 went to KOF 97, the one of
Mortal Kombat 2 to 3, the one of Metal Slug to a bootleg; Samurai Shodown did not match.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from emupipeline.core.titles import could_be_same, is_unofficial, variants

if TYPE_CHECKING:
    from pathlib import Path

GAMES = [
    ("mslug3b6", "mslug3", "Metal Slug 6 (bootleg of Metal Slug 3)"),
    ("mslug", "", "Metal Slug - Super Vehicle-001"),
    ("mslug2", "", "Metal Slug 2 - Super Vehicle-001/II (NGM-2410 ~ NGH-2410)"),
    ("mslugx", "", "Metal Slug X - Super Vehicle-001 (NGM-2500)"),
    ("kof97", "", "The King of Fighters '97 (NGM-2320)"),
    ("sf", "", "Street Fighter (US, set 1)"),
    ("sf2ce", "", "Street Fighter II': Champion Edition (World 920313)"),
    ("sf2", "", "Street Fighter II: The World Warrior (World 910522)"),
    ("doubledr", "", "Double Dragon (Neo-Geo)"),
    ("ddragonh", "", "Double Dragon (Boss hack)"),
    ("ddragon", "", "Double Dragon (World set 1)"),
    ("ddragonj", "ddragon", "Double Dragon (Japan set 1)"),
    ("ddtod", "", "Dungeons & Dragons: Tower of Doom (Europe 940412)"),
    ("ddsom", "", "Dungeons & Dragons: Shadow over Mystara (Europe 960619)"),
    ("samsho", "", "Samurai Shodown / Samurai Spirits (NGM-045)"),
    ("mk3", "", "Mortal Kombat 3 (rev 2.1)"),
    ("mk2", "", "Mortal Kombat II (rev L3.1)"),
    ("ffight", "", "Final Fight (World, set 1)"),
    ("avsp", "", "Alien vs. Predator (Europe 940520)"),
    ("dino", "", "Cadillacs and Dinosaurs (World 930201)"),
    ("outrun1", "", "Out Run (sitdown/upright, Rev B)"),
    ("simpsons", "", "The Simpsons (4 Players World, set 1)"),
    ("darius", "", "Darius (World, rev 2)"),
    ("darius2", "", "Darius II (triple screen) (Japan)"),
    ("arkanoid", "", "Arkanoid (World, older)"),
    ("arkgcbl", "arkanoid", "Arkanoid (Game Corporation bootleg, set 1)"),
    ("pacnpal", "", "Pac & Pal"),
    ("theglad", "", "The Gladiator / Shenjian (V101)"),
    ("gladiatr", "", "Gladiator (US)"),
    ("btzone", "", "Battlezone (rev 2)"),
    ("batlzone", "", "Battle Zone (bootleg of Mayday)"),
    ("block", "", "Block Block (World 911219 Joystick)"),
    ("blockgal", "", "Block (Game Corporation)"),
    ("zero", "", "Zero (bootleg of Defender, set 1)"),
    ("dkongf", "", "Donkey Kong Foundry (hack)"),
    ("blazer", "", "Blazer (Japan)"),
    ("sos", "", "SOS"),
    ("sosterm", "", "S.O.S."),
    ("doa", "", "Dead or Alive (Model 2B)"),
    ("doapp", "", "Dead Or Alive ++ (Japan)"),
]


@pytest.fixture
def dat(tmp_path: Path):
    from xml.sax.saxutils import escape, quoteattr

    from emupipeline.core.dat_manager import DatMaster

    lines = ["<datafile>"]
    for name, parent, title in GAMES:
        clone = f" cloneof={quoteattr(parent)}" if parent else ""
        lines.append(
            f'<game name="{name}"{clone}><description>{escape(title)}</description></game>'
        )
    path = tmp_path / "fbneo.dat"
    path.write_text("\n".join([*lines, "</datafile>"]), encoding="utf-8")
    return DatMaster(path, cache_dir=tmp_path / "cache")


class TestThePictureGoesToTheRightGame:
    @pytest.mark.parametrize(
        ("picture", "game"),
        [
            ("Metal Slug", "mslug"),
            ("Metal Slug 2", "mslug2"),
            ("Metal Slug X", "mslugx"),
            ("Street Fighter II (USA)", "sf2"),
            ("Street Fighter 2", "sf2"),
            ("Street Fighter", "sf"),
            ("Street Fighter II' Champion Edition", "sf2ce"),
            ("Double Dragon", "ddragon"),
            ("Samurai Shodown", "samsho"),
            ("Samurai Spirits", "samsho"),
            ("Mortal Kombat 2", "mk2"),
            ("King of Fighters 97, The", "kof97"),
            ("Simpsons, The", "simpsons"),
            ("OutRun", "outrun1"),
            (
                "Darius_II",
                "darius2",
            ),  # the "_" went away and joined the words: "dariusii" is not "darius 2"
            ("King_of_Fighters_97", "kof97"),
            ("Pac _ Pal", "pacnpal"),  # libretro replaces & with _
            (
                "Gladiator",
                "gladiatr",
            ),  # the equal title wins over the one that is different only in "The"
            ("The Gladiator", "theglad"),
            ("Battlezone", "btzone"),
            ("Battle Zone", "batlzone"),
            ("Block", "blockgal"),  # with uppercase it is a title; "block" is the name of the ROM
            ("Dead Or Alive ++", "doapp"),
            ("S.O.S.", "sosterm"),
        ],
    )
    def test_exact(self, dat, picture: str, game: str) -> None:
        found, kind, _ = dat.search_scored(f"{picture}.png")
        assert (found and found.name, kind) == (game, "exact_title")

    @pytest.mark.parametrize(
        ("picture", "game"),
        [("Cadilacs and Dinosaurs", "dino"), ("Aliens vs Predator", "avsp")],
    )
    def test_a_typo_is_forgiven(self, dat, picture: str, game: str) -> None:
        found, kind, _ = dat.search_scored(f"{picture}.png")
        assert (found and found.name, kind) == (game, "fuzzy")

    @pytest.mark.parametrize(
        "picture",
        [
            "The King of Fighters 98",
            "Metal Slug 7",
            "Mortal Kombat 4",
            "Final Fight 2",
            "Street Fighter III",
            "Street Fighter EX",
            "Double Dragon IV",
            "Dungeons & Dragons",  # it is good for two games
            "F-Zero (USA)",
            "Donkey Kong Country (USA)",
            "Skyblazer (Europe)",
        ],
    )
    def test_another_game_gets_nothing(self, dat, picture: str) -> None:
        assert dat.search_scored(f"{picture}.png") == (None, None, 0.0)

    def test_the_whole_title_beats_the_cut_one(self, dat) -> None:
        assert dat.search_scored("Samurai Shodown.png")[2] == 1.0
        assert dat.search_scored("Metal Slug.png")[2] == 0.99

    def test_the_full_description_finds_the_version(self, dat) -> None:
        """libretro: the name is the full description of the DAT, with _ in the place of & * / : and
        others."""
        for picture, game in {
            "Arkanoid (Game Corporation bootleg, set 1)": "arkgcbl",
            "Arkanoid (World, older)": "arkanoid",
            "Double Dragon (Japan set 1)": "ddragonj",
            "Street Fighter II__ Champion Edition (World 920313)": "sf2ce",
        }.items():
            found, kind, score = dat.search_scored(f"{picture}.png")
            assert (found and found.name, kind, score) == (game, "exact_title", 1.0)

    def test_an_unknown_version_loses_to_the_known_one(self, dat) -> None:
        found, _, score = dat.search_scored("Arkanoid (Brazil).png")
        assert found.name == "arkanoid" and 0.99 < score < 1.0


class TestScraperNames:
    """LaunchBox and Skraper put an ending in the name: none of their pictures matched."""

    @pytest.mark.parametrize(
        ("picture", "game"),
        [
            ("Street Fighter II_ The World Warrior-01", "sf2"),
            ("Metal Slug 2-03", "mslug2"),
            ("Darius.1b4e28ba-2fa1-11d2-883f-0016d3cca427-01", "darius"),
            ("sf2-image", "sf2"),
            ("sf2-thumb", "sf2"),
            ("kof97-marquee", "kof97"),
            ("Cadilacs and Dinosaurs-01", "dino"),
        ],
    )
    def test_the_ending_does_not_count(self, dat, picture: str, game: str) -> None:
        found, _, _ = dat.search_scored(f"{picture}.png")
        assert found and found.name == game

    def test_a_year_is_not_an_ending(self, dat) -> None:
        assert dat.search_scored("Arkanoid-97.png")[0] is None

    @pytest.mark.parametrize(
        ("picture", "base", "kind"),
        [
            ("sf2-marquee", "sf2", "marquees"),
            ("sf2-Screenshot", "sf2", "screenshots"),
            ("sf2-image", "sf2", ""),
            ("Metal Slug-01", "Metal Slug", ""),
            ("sf2", "sf2", ""),
            ("Galaga-88", "Galaga-88", ""),
        ],
    )
    def test_picture_name(self, picture: str, base: str, kind: str) -> None:
        from emupipeline.core.titles import picture_name

        assert picture_name(picture) == (base, kind)


class TestParts:
    def test_variants(self) -> None:
        assert variants("Fatal Fury 3 - Road / Garou Densetsu III: Tatakai (NGM-069)") == (
            ["fatal fury 3 road garou densetsu 3 tatakai", "fatal fury 3 road",
             "garou densetsu 3 tatakai"],
            ["fatal fury 3", "garou densetsu 3"],
        )  # fmt: skip
        assert variants("(all in parentheses)") == ([], [])

    @pytest.mark.parametrize(
        ("a", "b", "same"),
        [
            ("final fight", "final fight 2", False),
            ("street fighter alpha", "street fighter zero", False),
            ("street fighter ex", "street fighter", False),
            ("aliens versus predator", "alien vs predator", True),
            ("cadilacs dinosaurs", "cadillacs dinosaurs", True),
        ],
    )
    def test_could_be_same(self, a: str, b: str, same: bool) -> None:
        assert could_be_same(a, b) is same and could_be_same(b, a) is same

    def test_unofficial(self) -> None:
        assert is_unofficial("Double Dragon (Boss hack)") and is_unofficial("X (HB, v1)")
        assert not is_unofficial("Shackled (US)")

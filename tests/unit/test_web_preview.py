"""Preview of a preset in the panel (EVS-WO-003 T11): only folders of the config, only the cache."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi", reason="the extra [web] is not installed")
pytest.importorskip("httpx", reason="httpx is not installed")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip before the import

from emupipeline.core.hashing import file_sha256  # noqa: E402 — importorskip before the import
from emupipeline.web import preview  # noqa: E402 — importorskip before the import
from emupipeline.web.runner import JobManager  # noqa: E402 — importorskip before the import
from emupipeline.web.server import create_app  # noqa: E402 — importorskip before the import

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def setup(config_factory: Any, tmp_project: Path, fake_magick: Any) -> Any:
    config_factory()
    imgs = tmp_project / "output" / "images"
    (imgs / "arcade").mkdir(parents=True, exist_ok=True)
    (imgs / "arcade" / "sf2.png").write_bytes((FIXTURES / "valid.png").read_bytes())
    with TestClient(create_app(JobManager())) as client:
        yield client, imgs, tmp_project


def _preview(client: Any, **body: Any) -> Any:
    payload = {"folder": "images", "image": "arcade/sf2.png", "preset": "sharpen_light"}
    return client.post("/api/imaging/preview", json={**payload, **body})


class TestLists:
    def test_presets_and_images(self, setup: Any) -> None:
        client, _, _ = setup
        names = client.get("/api/imaging/presets").json()["presets"]
        assert "sharpen_light" in names and "old_scan" in names
        images = client.get("/api/imaging/images", params={"folder": "images"}).json()
        assert images["images"] == ["arcade/sf2.png"]

    def test_unknown_folder_key(self, setup: Any) -> None:
        client, _, _ = setup
        assert client.get("/api/imaging/images", params={"folder": "/etc"}).status_code == 400


def test_a_latin1_name_does_not_break_the_list(setup: Any) -> None:
    """A name from an old disk (not UTF-8) stopped the full list: "Internal error of the panel"."""
    client, folder, _ = setup
    (folder / os.fsdecode(b"lat\xe7.png")).write_bytes(b"x")
    (folder / "sf2.png").write_bytes(b"x")
    answer = client.get("/api/imaging/images", params={"folder": "images"})
    assert answer.status_code == 200 and "sf2.png" in answer.json()["images"]
    body = b'{"folder": "images", "image": "lat\\udce7.png", "preset": "sharpen_light"}'
    answer = client.post(
        "/api/imaging/preview", content=body, headers={"content-type": "application/json"}
    )
    assert answer.status_code == 422 and "UTF-8" in answer.json()["detail"]


class TestPreview:
    def test_before_and_after_are_served_from_the_cache(self, setup: Any) -> None:
        client, imgs, tmp_project = setup
        before = {p: file_sha256(p) for p in imgs.rglob("*") if p.is_file()}
        r = _preview(client)
        assert r.status_code == 200, r.text
        data = r.json()
        for key in ("before", "after"):
            got = client.get(f"/api/imaging/preview/{data[key]}")
            assert got.status_code == 200 and got.content
        assert {p: file_sha256(p) for p in imgs.rglob("*") if p.is_file()} == before
        cache = tmp_project / ".cache" / "previews"
        assert sorted(p.name for p in cache.iterdir()) == sorted([data["before"], data["after"]])

    @pytest.mark.parametrize(
        ("body", "status"),
        [
            ({"image": "../../config.yaml"}, 400),
            ({"image": "/etc/passwd"}, 400),
            ({"folder": "does_not_exist"}, 400),
            ({"preset": "ghost"}, 400),
            ({"image": "arcade/does_not_exist.png"}, 404),
        ],
    )
    def test_refusals(self, setup: Any, body: dict[str, str], status: int) -> None:
        client, _, _ = setup
        assert _preview(client, **body).status_code == status

    @pytest.mark.parametrize("name", ["secret.txt", "0123456789abcdef-after.sh", "abc"])
    def test_only_cache_names_are_served(self, setup: Any, name: str) -> None:
        """A file that is IN the cache is also served only if it has the name of a preview."""
        client, _, tmp_project = setup
        cache = tmp_project / ".cache" / "previews"
        cache.mkdir(parents=True)
        (cache / name).write_text("no output", encoding="utf-8")
        assert client.get(f"/api/imaging/preview/{name}").status_code == 404

    def test_cache_is_bounded(self, setup: Any) -> None:
        from emupipeline.web import preview

        client, imgs, tmp_project = setup
        for i in range(preview.CACHE_FILES + 5):
            (imgs / f"g{i}.png").write_bytes((FIXTURES / "valid.png").read_bytes() + bytes([i]))
            assert _preview(client, image=f"g{i}.png").status_code == 200
        cache = tmp_project / ".cache" / "previews"
        assert len(list(cache.iterdir())) <= preview.CACHE_FILES


class TestCacheIsSafe:
    def test_changing_a_preset_changes_the_preview(self, setup: Any, programs: Any) -> None:
        """Same name, different recipe: the old preview must not come back from the cache."""
        from emupipeline.core import presets

        client, _, _ = setup
        first = _preview(client).json()["after"]
        other = presets.parse([{"resize": {"width": 64, "height": 64}}])
        with __import__("unittest.mock").mock.patch.object(presets, "resolve", return_value=other):
            second = _preview(client).json()["after"]
        assert first != second

    def test_failed_render_leaves_nothing_in_the_cache(
        self, setup: Any, programs: Any, fake_magick: Any
    ) -> None:
        """magick that writes a half and fails: the next request makes it again."""
        client, _, tmp_project = setup

        def half_written(cmd: list[str]) -> Any:
            out = cmd[-1].split(":", 1)[1]
            Path(out).write_bytes(b"a half")
            return (1, "", "magick stopped")

        programs.on("magick", half_written)
        assert _preview(client).status_code == 500
        cache = tmp_project / ".cache" / "previews"
        assert [p.name for p in cache.iterdir() if "after" in p.name or "tmp" in p.name] == []

    def test_failed_render_leaves_no_orphan_before(
        self, setup: Any, programs: Any, fake_magick: Any
    ) -> None:
        """A "before" without an "after" stayed in the cache forever (and counted in the limit)."""
        client, _, tmp_project = setup
        programs.on("magick", lambda cmd: (1, "", "magick stopped"))
        assert _preview(client).status_code == 500
        assert list((tmp_project / ".cache" / "previews").iterdir()) == []

    def test_a_pair_missing_its_before_is_made_again(self, setup: Any) -> None:
        """Cache with only the "after": it returned a "before" that gave 404."""
        client, _, tmp_project = setup
        first = _preview(client).json()
        (tmp_project / ".cache" / "previews" / first["before"]).unlink()
        second = _preview(client).json()
        assert second == first
        assert client.get(f"/api/imaging/preview/{second['before']}").status_code == 200

    def test_a_pair_missing_its_after_is_made_again(self, setup: Any) -> None:
        client, _, tmp_project = setup
        first = _preview(client).json()
        (tmp_project / ".cache" / "previews" / first["after"]).unlink()
        assert _preview(client).json() == first
        assert client.get(f"/api/imaging/preview/{first['after']}").status_code == 200

    def test_pruning_keeps_or_drops_whole_pairs(self, tmp_path: Path) -> None:
        """By the mtime of each file, the "before" (older) went out and the "after" stayed."""
        import os

        from emupipeline.web import preview

        pairs = preview.CACHE_FILES // 2 + 1
        for i in range(pairs):
            ident = f"{i:016x}"
            for side, mtime in (("before", 1000 + i), ("after", 2000 + i)):
                f = tmp_path / f"{ident}-{side}.png"
                f.write_bytes(b"x")
                os.utime(f, ns=(mtime * 10**9, mtime * 10**9))
        # The pair 0 has the oldest "before" of all and the newest "after" of all.
        newest = 10**6 * 10**9
        os.utime(tmp_path / f"{0:016x}-after.png", ns=(newest, newest))
        preview._prune(tmp_path)
        left = sorted(p.name for p in tmp_path.iterdir())
        idents = {name[:16] for name in left}
        assert len(left) == 2 * len(idents) == preview.CACHE_FILES
        assert f"{0:016x}" in idents and f"{1:016x}" not in idents  # the oldest pair goes out

    def test_magick_timeout_is_a_clean_error(self, setup: Any, programs: Any) -> None:
        import subprocess

        def slow(cmd: list[str]) -> Any:
            raise subprocess.TimeoutExpired(cmd, 300)

        client, _, _ = setup
        programs.on("magick", slow)
        r = _preview(client)
        assert r.status_code == 500 and "ImageMagick" in r.json()["detail"]

    def test_nul_byte_is_refused(self, setup: Any) -> None:
        client, _, _ = setup
        assert _preview(client, image="arcade/sf2\x00.png").status_code == 400


class TestLongList:
    def test_the_total_is_told_and_the_filter_reaches_the_rest(
        self, config_factory, monkeypatch
    ) -> None:
        cfg = config_factory()
        folder = Path(str(cfg.get("paths", "images")))
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("a.png", "b.png", "Zelda.png"):
            (folder / name).write_bytes(b"x")
        monkeypatch.setattr(preview, "LIST_LIMIT", 2)
        assert preview.list_images(cfg, "images") == (["Zelda.png", "a.png"], 3)
        assert preview.list_images(cfg, "images", " ZEL ") == (["Zelda.png"], 1)


def test_a_preset_that_would_clear_everything_says_so(setup: Any, monkeypatch: Any) -> None:
    """It is not a failure of ImageMagick: the picture has one color only."""
    from emupipeline.core import imaging
    from emupipeline.core.config import get_config

    def clears(*_args: Any, **_kw: Any) -> None:
        raise imaging.NothingLeftError("the preset would erase the full picture")

    monkeypatch.setattr(imaging, "apply", clears)
    with pytest.raises(preview.PreviewError, match="^Nothing to show: the preset") as caught:
        preview.make_preview(get_config(), "images", "arcade/sf2.png", "transparent_logo")
    assert caught.value.status == 400

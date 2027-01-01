"""
Configuration: `load_config()` reads and validates (EVS-WO-001 T13b; database from EVS-WO-006).

The configuration is in a SQLite database with a history (`core.settings`, D23). The panel and
`emupipeline config` write to it. The old config.yaml is only imported.

- `parse(raw, origin)`: migrates old versions, resolves paths, and validates. It refuses with
  `ConfigError`, one field for each error.
- `load_config()`: the current version of the database (`load_config(path)`: a file).
- `get_config()`: the config of the process, loaded at the first call (never at the import). The
  entry points load it (cli, panel, catalog, tools); the `Pipeline` keeps the config of each run in
  the `RunContext`.
- `reload_config()`: loads again for the next runs. A run in progress continues with the config of
  its start.
- `cfg`: old name, which stays for one version. It gives a DeprecationWarning.

Relative paths in `paths` are resolved against `global.base_dir`.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import warnings
from pathlib import Path
from typing import Any

import yaml

from emupipeline.core.config_schema import (
    ConfigError,
    ConfigSchema,
    FieldError,
    PathsConfig,
    load_and_validate,
)

# Version of the format of the configuration. A configuration newer than the code is refused.
SCHEMA_VERSION = 10


class _Refused(Exception):
    """A migration cannot decide alone (it becomes a ConfigError)."""

    def __init__(self, field: str, value: Any, message: str) -> None:
        super().__init__(message)
        self.error = FieldError(field, value, message)


def _migrate_0_to_1(raw: dict[str, Any]) -> str:
    raw["schema_version"] = 1
    return "config without schema_version: used as version 0 and read as version 1"


# Old default value of each key: if it is equal, there is nothing to move.
_OLD_BINARY_DEFAULTS = {
    "chdman_bin": "chdman",
    "dolphin_bin": "DolphinTool",
    "maxcso_bin": "maxcso",
}


def _migrate_1_to_2(raw: dict[str, Any]) -> str:
    """Separate paths of programs → tools.<id>.path (EVS-WO-003 T3)."""
    from emupipeline.core.config_schema import MOVED_BINARY_KEYS

    raw["schema_version"] = 2
    tools = raw.get("tools") or {}
    moved: list[str] = []
    for (section, key), tool in MOVED_BINARY_KEYS.items():
        block = raw.get(section)
        if not isinstance(block, dict) or key not in block:
            continue
        value = block.pop(key)
        if not value or value == _OLD_BINARY_DEFAULTS.get(key):
            continue
        if tool in tools:
            raise _Refused(
                f"tools.{tool}.path",
                value,
                f"{section}.{key} and tools.{tool}.path are both in the configuration. Keep "
                f"only tools.{tool}.path.",
            )
        tools[tool] = {"path": str(value)}
        moved.append(f"{section}.{key} → tools.{tool}.path")
    if tools:
        raw["tools"] = tools
    if not moved:
        return "config version 1: no program path to move; read as version 2"
    return "config version 1, read as version 2: " + "; ".join(moved)


def _engine_to_model(up: dict[str, Any]) -> list[str]:
    engine = up.pop("engine", None)
    scale = up.get("scale", 2)
    if engine == "waifu2x":
        up["model"] = "realesrgan-x4plus-anime"
        return ["upscale.engine waifu2x → upscale.model realesrgan-x4plus-anime"]
    if engine == "realesrgan":
        # realesrgan-ncnn-vulkan without -n used the realesr-animevideov3 of the requested scale.
        up["model"] = f"realesr-animevideov3-x{scale}"
        return [
            f"upscale.engine realesrgan → upscale.model realesr-animevideov3-x{scale} (the "
            "same as before; for covers and scans, realesrgan-x4plus is better)"
        ]
    return []


def _migrate_2_to_3(raw: dict[str, Any]) -> str:
    """One upscaler only (upscayl-bin): engine → model (EVS-WO-003 T6)."""
    raw["schema_version"] = 3
    up = raw.get("upscale")
    up = up if isinstance(up, dict) else {}
    notes = _engine_to_model(up)
    workers = up.pop("workers", None)
    if workers is not None:
        up["threads"] = f"1:{workers}:1"
        notes.append(f"upscale.workers {workers} → upscale.threads 1:{workers}:1")
    for dead in ("noise", "recursive"):
        if dead in up:
            up.pop(dead)
            notes.append(f"upscale.{dead} removed (it was never used)")
    if up:
        raw["upscale"] = up
    tools = raw.get("tools")
    if isinstance(tools, dict):
        for old in ("waifu2x", "realesrgan"):
            if tools.pop(old, None) is not None:
                notes.append(f"tools.{old} removed (the upscaler is upscayl now)")
    if not notes:
        return "config version 2, read as version 3 (nothing to change)"
    return "config version 2, read as version 3: " + "; ".join(notes)


def _migrate_3_to_4(raw: dict[str, Any]) -> str:
    """The sharpening of the upscale becomes a preset: upscale.post_preset (EVS-WO-003 T10)."""
    raw["schema_version"] = 4
    up = raw.get("upscale")
    if not isinstance(up, dict) or not ({"post_process", "unsharp"} & set(up)):
        return "config version 3, read as version 4 (nothing to change)"
    enabled = up.pop("post_process", True)
    spec = str(up.pop("unsharp", "0x1.0+1.0+0.02"))
    if not enabled:
        up["post_preset"] = None
        return "upscale.post_process false → upscale.post_preset empty"
    numbers = [float(x) for x in spec.replace("x", "+").split("+")]
    radius, sigma, amount, threshold = (numbers + [1.0, 0.02][len(numbers) - 2 :])[:4]
    if (radius, sigma, amount, threshold) == (0, 1.0, 1.0, 0.02):
        up["post_preset"] = "nitidez_upscale"
        return "upscale.unsharp (default) → upscale.post_preset nitidez_upscale"
    imaging = raw.setdefault("imaging", {})
    imaging.setdefault("presets", {})["upscale_unsharp"] = [
        {"unsharp": {"radius": radius, "sigma": sigma, "amount": amount, "threshold": threshold}}
    ]
    up["post_preset"] = "upscale_unsharp"
    return f"upscale.unsharp {spec} → imaging.presets.upscale_unsharp (upscale.post_preset)"


def _migrate_4_to_5(raw: dict[str, Any]) -> str:
    """One folder for each type of media; work in place (EVS-WO-005 T1)."""
    raw["schema_version"] = 5
    notes = []
    paths = raw.get("paths")
    if isinstance(paths, dict):
        if "output_imgs" in paths:
            paths["images"] = paths.pop("output_imgs")
            notes.append("paths.output_imgs → paths.images")
        if "input_imgs" in paths:
            inbox = paths.pop("input_imgs")
            if inbox != paths.get("images"):
                paths["images_inbox"] = inbox
                notes.append("paths.input_imgs → paths.images_inbox")
            else:
                notes.append("paths.input_imgs is the same as paths.images: no inbox")
        if "videos_dir" in paths:
            paths["videos"] = paths.pop("videos_dir")
            notes.append("paths.videos_dir → paths.videos")
    from emupipeline.core.config_schema import REMOVED_V5

    for keys, why in REMOVED_V5.items():
        holder: Any = raw
        for key in keys[:-1]:
            holder = holder.get(key) if isinstance(holder, dict) else None
        if isinstance(holder, dict) and keys[-1] in holder:
            del holder[keys[-1]]
            notes.append(f"{'.'.join(keys)} removed ({why})")
    return "; ".join(notes) or "config version 4, read as version 5 (nothing to change)"


def _migrate_5_to_6(raw: dict[str, Any]) -> str:
    """`roms.organize_subfolders` started to operate (D30): before, it did nothing when it was on."""
    raw["schema_version"] = 6
    roms = raw.get("roms")
    if isinstance(roms, dict) and roms.pop("organize_subfolders", False):
        return (
            "roms.organize_subfolders is now off: before, it did nothing; now it would make "
            "one folder for each driver (set it to on again if you want this)"
        )
    return ""  # nothing to tell


def _without_device(name: Any, user: dict[str, Any]) -> Any:
    """normalizar_capa_deck/_tv → normalizar_capa (your own preset with the old name stays)."""
    old = isinstance(name, str) and name.startswith("normalizar_") and name not in user
    return name.removesuffix("_deck").removesuffix("_tv") if old else name


def _dict_at(raw: dict[str, Any], *keys: str) -> dict[str, Any]:
    """The dictionary in `keys`; an empty (loose) one if it does not exist."""
    data: Any = raw
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _migrate_6_to_7(raw: dict[str, Any]) -> str:
    """Removed: permanent deletion, the copy of the step compare_folders, the KPI step, the size
    `deck` (D34)."""
    raw["schema_version"] = 7
    notes = []
    if _dict_at(raw, "safety").pop("delete_mode", None) == "permanent":
        notes.append(
            "safety.delete_mode: permanent does not exist now: the files that a step "
            "replaces stay in .emupipeline-original and use disk space until emupipeline "
            "trash purge"
        )
    compare = _dict_at(raw, "compare")
    copied = compare.pop("copy_common", False)
    folder = compare.pop("output_dir", None)
    if copied and folder:
        notes.append(f"compare.copy_common does not exist now: the folder {folder} stays as it is")
    _dict_at(raw, "safety", "breaker", "steps").pop("kpi_report", None)

    user = _dict_at(raw, "imaging", "presets")
    device = _dict_at(raw, "imaging", "normalize").pop("device", "deck")
    profiles = _dict_at(raw, "imaging", "normalize", "profiles")
    for media, preset in profiles.items():
        own = f"{preset}_{device}"
        profiles[media] = own if own in user else _without_device(preset, user)
    for keys, field in ((("imaging", "apply"), "preset"), (("upscale",), "post_preset")):
        holder = _dict_at(raw, *keys)
        if field in holder:
            holder[field] = _without_device(holder[field], user)
    if device == "deck" and _dict_at(raw, "imaging").get("normalize") is not None:
        notes.append("imaging.normalize.device does not exist now: the step uses 1920x1080")
    return "; ".join(notes)


# source version → migration to the next one (in memory; the file does not change)
def _migrate_7_to_8(raw: dict[str, Any]) -> str:
    """The default is now the structure of ES-DE; an existing config stays as it was (D36)."""
    raw["schema_version"] = 8
    _dict_at(raw, "ports").pop("rename_plus_folders", None)  # no step read it
    if raw.get("images") is None:
        raw["images"] = {}
    if not isinstance(raw["images"], dict) or "organization_mode" in raw["images"]:
        return ""
    raw["images"]["organization_mode"] = "subfolders"
    return "images.organization_mode stays subfolders; for ES-DE to find the pictures: es-de"


def _migrate_8_to_9(raw: dict[str, Any]) -> str:
    """The sharpness of the triage is now measured in a different way: the old limits are not valid."""
    raw["schema_version"] = 9
    limits = _dict_at(_dict_at(raw, "imaging"), "triage")
    old = {"blur_sharpness": 0.005, "pixel_art_min_sharpness": 0.05}
    changed = [k for k, v in old.items() if limits.pop(k, v) != v]
    if not changed:
        return ""
    return (
        f"imaging.triage: {', '.join(changed)} removed; the sharpness is now blur_detail (0 to 1)"
    )


def _migrate_9_to_10(raw: dict[str, Any]) -> str:
    """The presets have English names (D41). A preset of the user with an old name stays."""
    from emupipeline.core.presets import RENAMED

    raw["schema_version"] = 10
    user = _dict_at(raw, "imaging", "presets")
    names = {old: new for old, new in RENAMED.items() if old not in user}
    changed: dict[str, str] = {}
    fields = [
        (_dict_at(raw, "imaging", "apply"), "preset"),
        (_dict_at(raw, "upscale"), "post_preset"),
    ]
    profiles = _dict_at(raw, "imaging", "normalize", "profiles")
    for holder, field in [*fields, *((profiles, media) for media in profiles)]:
        old = holder.get(field)
        if isinstance(old, str) and old in names:
            holder[field] = changed[old] = names[old]
    if not changed:
        return ""
    return "presets have new names: " + ", ".join(f"{a} → {b}" for a, b in changed.items())


_MIGRATIONS = {
    0: _migrate_0_to_1,
    1: _migrate_1_to_2,
    2: _migrate_2_to_3,
    3: _migrate_3_to_4,
    4: _migrate_4_to_5,
    5: _migrate_5_to_6,
    6: _migrate_6_to_7,
    7: _migrate_7_to_8,
    8: _migrate_8_to_9,
    9: _migrate_9_to_10,
}


class AppConfig:
    """Loaded config. Immutable: to change it, save a different version and load it again."""

    __slots__ = ("_notes", "_origin", "_revision", "_schema")

    def __init__(
        self,
        schema: ConfigSchema,
        origin: str,
        notes: tuple[str, ...] = (),
        revision: int | None = None,
    ) -> None:
        self._schema = schema
        self._origin = origin
        self._notes = notes
        self._revision = revision

    @property
    def schema(self) -> ConfigSchema:
        """The validated schema (pydantic)."""
        return self._schema

    @property
    def origin(self) -> str:
        """Its origin: the database (with the version) or the file."""
        return self._origin

    @property
    def revision(self) -> int | None:
        """Version in the settings database (None: read from a file)."""
        return self._revision

    @property
    def notes(self) -> tuple[str, ...]:
        """What the migration in memory changed (empty if nothing)."""
        return self._notes

    @property
    def base_dir(self) -> Path:
        """The resolved global.base_dir."""
        base: Path = self._schema.global_.base_dir
        return base

    def get(self, section: str, key: str | None = None, default: Any = None) -> Any:
        """
        Access that is compatible with v4.

        config.get("global", "threads")  → int
        config.get("paths", "dat_file")  → Path
        config.get("images")             → sub-object with attributes
        """
        obj = getattr(self._schema, "global_" if section == "global" else section, None)
        if obj is None:
            return default
        if key is None:
            return obj
        return getattr(obj, key, default)

    def __getstate__(self) -> dict[str, Any]:
        """AppConfig goes between processes (ExecutorType.PROCESS)."""
        return {
            "schema": self._schema,
            "origin": self._origin,
            "notes": self._notes,
            "revision": self._revision,
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._schema = state["schema"]
        self._origin = state["origin"]
        self._notes = state["notes"]
        self._revision = state["revision"]


# Start of the notes about an old config.yaml: the log shows them as a warning.
LEGACY_NOTE = "old config.yaml:"


class NotConfigured(FileNotFoundError):
    """There is no configuration yet: not in the database, and no old config.yaml to import."""


def legacy_config_path() -> Path | None:
    """
    The old config.yaml that EMUPIPELINE_CONFIG points to, if it exists.

    The ./config.yaml of the current folder is not imported automatically. The current folder can be
    a downloaded package, and the file could point tools.<id>.path to any program. To use it:
    `emupipeline config import config.yaml`.
    """
    env = os.environ.get("EMUPIPELINE_CONFIG")
    if env:
        p = Path(env)
        if p.exists():
            return p
        raise FileNotFoundError(f"EMUPIPELINE_CONFIG points to a file that does not exist: {p}")
    return None


def read_file(path: Path) -> dict[str, Any]:
    """Read a config from a file: JSON (exported) or YAML (the old format)."""
    text = Path(path).read_text(encoding="utf-8")
    raw = json.loads(text) if Path(path).suffix.lower() == ".json" else yaml.safe_load(text)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(Path(path).name, [FieldError("(config)", raw, "it is not a dictionary")])
    return raw


def parse(raw: dict[str, Any], origin: str) -> tuple[ConfigSchema, dict[str, Any], list[str]]:
    """
    Migrate, resolve, and validate, without a change to `raw`.

    Return the schema, the migrated data (what is kept, with `schema_version`), and the notes of the
    migration. Refuse with `ConfigError` (field by field).
    """
    migrated = copy.deepcopy(raw)
    notes = _migrate(migrated, origin)
    work = copy.deepcopy(migrated)

    # Resolve the relative paths of `paths` from base_dir
    for section in ("global", "paths"):
        if work.get(section) is not None and not isinstance(work[section], dict):
            raise ConfigError(origin, [FieldError(section, work[section], "must be a dictionary")])
    base_dir_raw = (work.get("global") or {}).get("base_dir", "~/emupipeline")
    # $VAR as in the schema (config_schema._expand_path) and in core.paths.resolve_user_path.
    base = Path(os.path.expandvars(str(base_dir_raw))).expanduser().resolve()
    paths_raw = work["paths"] = work.get("paths") or {}
    for key, field in PathsConfig.model_fields.items():
        if field.default is not None:  # the default folder also starts from the base_dir
            paths_raw.setdefault(key, str(field.default))
    for key, val in paths_raw.items():
        # An empty value stays as it is: the schema refuses it (base / "" would be the base_dir
        # itself).
        if not (isinstance(val, str) and val.strip()):
            continue
        # $VAR first (as core.paths.resolve_user_path): "$ROMS/x.dat" is absolute.
        expanded = os.path.expandvars(val)
        paths_raw[key] = expanded if expanded.startswith(("/", "~")) else str(base / expanded)

    work.pop("schema_version", None)
    schema = load_and_validate(origin, work)
    _check_safe_paths(schema, origin)
    return schema, migrated, notes


def load_config(path: Path | None = None) -> AppConfig:
    """
    The config: from a file (`path`) or, without `path`, from the settings database.

    If the database is empty, an old config.yaml is imported one time (the file does not change).
    After that, the database is used and the file is ignored, with a warning.

    Raises:
        NotConfigured: nothing in the database and no config.yaml to import.
        ConfigError (SystemExit): incorrect value, dangerous path, or newer version.
    """
    if path is not None:
        schema, _data, migration = parse(read_file(Path(path)), Path(path).name)
        return AppConfig(schema, str(Path(path).resolve()), tuple(migration))

    from emupipeline.core import settings

    rev = settings.current()
    if rev is None:
        legacy = legacy_config_path()
        if legacy is None:
            hint = (
                "\nThere is a config.yaml in this folder. To use it: emupipeline config "
                "import config.yaml"
                if (Path.cwd() / "config.yaml").is_file()
                else ""
            )
            raise NotConfigured(
                "Nothing is configured yet.\nOpen the panel (emupipeline --web) and fill in "
                "the Settings, or import a file: emupipeline config import <file>." + hint
            )
        rev = settings.import_file(legacy)
        notes: tuple[str, ...] = (
            f"{LEGACY_NOTE} {legacy} imported to {settings.settings_path()} (version "
            f"{rev.id}); from now on, the database applies.",
        )
    else:
        notes = ()
        try:
            legacy = legacy_config_path()
        except FileNotFoundError:  # old variable: the database is used, there is nothing to tell
            legacy = None
        if legacy is not None:
            notes = (
                f"{LEGACY_NOTE} {legacy} ignored: the configuration is in "
                f"{settings.settings_path()}. To use the file: emupipeline config import "
                f"{legacy}",
            )
    origin = f"{settings.settings_path()} (version {rev.id})"
    schema, _data, migration = parse(rev.data, origin)
    return AppConfig(schema, origin, notes + rev.notes + tuple(migration), rev.id)


def _migrate(raw: dict[str, Any], origin: str) -> list[str]:
    version = raw.get("schema_version", 0)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ConfigError(
            origin, [FieldError("schema_version", version, "schema_version is not valid")]
        )
    if version > SCHEMA_VERSION:
        raise ConfigError(
            origin,
            [
                FieldError(
                    "schema_version",
                    version,
                    "the configuration is from a newer version of EmuPipeline (this program "
                    f"reads up to {SCHEMA_VERSION}). Update the program.",
                )
            ],
        )
    notes = []
    try:
        while version < SCHEMA_VERSION:
            note = _MIGRATIONS[version](raw)
            if note:
                notes.append(note)
            version += 1
    except _Refused as exc:
        raise ConfigError(origin, [exc.error]) from None
    except (ValueError, TypeError, AttributeError) as exc:
        # Old value with the incorrect type (example: upscale.unsharp "abc"): refuse, without a
        # traceback.
        raise ConfigError(
            origin,
            [
                FieldError(
                    f"schema_version {version}", None, (f"the migration is not possible: {exc}")
                )
            ],
        ) from None
    raw["schema_version"] = SCHEMA_VERSION
    return notes


# ---------------------------------------------------------------------------
# Config of the process (entry points)
# ---------------------------------------------------------------------------

_current: AppConfig | None = None
_lock = threading.Lock()


def get_config() -> AppConfig:
    """The config of the process; loaded at the first call."""
    global _current
    with _lock:
        if _current is not None:
            return _current
        _current = load_config()
        loaded = _current
    if loaded.notes:
        from emupipeline.core.logger import setup_logger

        # DEBUG: the --json output of the tools cannot get more lines, and an old version does not
        # need an action of the user. An old config.yaml (ignored, or imported now) needs one:
        # WARNING.
        log = setup_logger("Config")
        for note in loaded.notes:
            (log.warning if note.startswith(LEGACY_NOTE) else log.debug)(note)
    return loaded


def set_config(config: AppConfig | None) -> None:
    """Replace the config of the process (None: load again at the next get_config)."""
    global _current
    with _lock:
        _current = config


def reload_config() -> AppConfig:
    """Read the configuration again for the next runs."""
    config = load_config()
    set_config(config)
    return config


def reset_config() -> None:
    """Forget the loaded config (tests)."""
    set_config(None)


def __getattr__(name: str) -> Any:
    """`cfg` still operates for one version, with a warning (use get_config)."""
    if name == "cfg":
        warnings.warn(
            "emupipeline.core.config.cfg is obsolete; use get_config()",
            DeprecationWarning,
            stacklevel=2,
        )
        return get_config()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _check_safe_paths(schema: Any, origin: str) -> None:
    """
    Refuse dangerous paths at the load (EVS-WO-001, T1).

    - Each folder can be outside the base_dir, but never `/` or the full home folder.
    - The master DAT is not in the folder that the step dat_split writes again.
    """
    from emupipeline.core.paths import (
        UnsafePathError,
        ensure_not_root,
        resolve_user_path,
    )

    base = Path(schema.global_.base_dir)
    try:
        ensure_not_root(base, key="global.base_dir")
        for key, value in _iter_dirs(schema):
            ensure_not_root(resolve_user_path(base, value), key=key)
    except UnsafePathError as exc:
        raise ConfigError(origin, [FieldError(exc.key, exc.value, exc.reason)]) from None
    master = _master_dat_inside_output_dats(schema, base)
    if master:
        raise ConfigError(origin, master)


def _master_dat_inside_output_dats(schema: Any, base: Path) -> list[FieldError]:
    """A master DAT in paths.output_dats would be removed from the folder by the step dat_split."""
    from emupipeline.core.paths import resolve_user_path

    dat = getattr(schema.paths, "dat_file", None)
    dats = getattr(schema.paths, "output_dats", None)
    if not dat or not dats:
        return []
    folder = resolve_user_path(base, dats)
    if folder not in resolve_user_path(base, dat).parents:
        return []
    return [
        FieldError(
            "paths.dat_file",
            dat,
            f"is in paths.output_dats ({folder}); “Split DAT” writes that folder again",
        )
    ]


def _iter_dirs(schema: Any) -> list[tuple[str, Any]]:
    """Paths of the config that the program reads or writes (not the ones that it deletes)."""
    items: list[tuple[str, Any]] = []
    for name, value in vars(schema.paths).items():
        if value is not None and not name.startswith("bin_"):
            items.append((f"paths.{name}", value))
    for section, names in (
        ("ports", ("source_dir", "output_dir")),
        ("compare", ("source_a", "source_b")),
        ("compress", ("output_dir",)),
    ):
        obj = getattr(schema, section, None)
        for name in names:
            value = getattr(obj, name, None) if obj is not None else None
            if value:
                items.append((f"{section}.{name}", value))
    return items

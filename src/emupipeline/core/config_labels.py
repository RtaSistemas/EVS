"""
Name of each field of the configuration, as the Settings screen shows it.

The key (`videos.crf`) is the one that the terminal and the file use, and it is visible next to it.
New field in the schema: add its name here
(tests/unit/test_config.py::TestDescriptions::test_every_field_has_a_readable_name).
"""

from __future__ import annotations

from typing import Any

from emupipeline.core.config_schema import ConfigSchema, default_threads

LABELS: dict[str, str] = {
    "global.base_dir": "Base folder",
    "global.logging_level": "Log detail",
    "global.threads": "Files at the same time",
    "global.structured_logging": "Log in JSON",
    "paths.dat_file": "Master DAT",
    "paths.catver_ini": "Categories (catver.ini)",
    "paths.input_roms": "Your ROMs",
    "paths.output_roms": "Organized ROMs",
    "paths.images": "Pictures (covers, screenshots, logos)",
    "paths.images_inbox": "Pictures to organize",
    "paths.videos": "Videos",
    "paths.output_xml": "gamelist.xml",
    "paths.output_dats": "Generated DATs",
    "paths.output_reports": "Reports",
    "paths.output_logs": "Logs",
    "paths.catalog_db": "Catalog database",
    "paths.dats_dir": "Downloaded DATs",
    "scan.recursive": "Read subfolders",
    "scan.max_depth": "Subfolder levels",
    "roms.enable_igir": "Use IGIR",
    "roms.split_by_driver": "One DAT for each system",
    "roms.combined_filename": "Name of the single DAT",
    "roms.organize_subfolders": "One subfolder for each system",
    "roms.merge_mode": "How to merge clones",
    "roms.filter_regions": "Sequence of the regions",
    "roms.threads_io": "Copies at the same time",
    "roms.generate_bios_file": "Separate DAT for BIOS",
    "roms.bios_filename": "Name of the BIOS DAT",
    "roms.exclude_clones": "One game for each family",
    "roms.igir_timeout_min": "Maximum time (minutes)",
    "roms.blacklist": "Words that remove a game",
    "images.organization_mode": "Division into folders",
    "images.media_folder": "System/type of the picture",
    "images.mode": "Link or copy",
    "images.overwrite": "Replace the files that exist",
    "images.fuzzy_threshold": "Minimum similarity of the name",
    "images.valid_extensions": "Picture types",
    "images.fuzzy_action": "Similar name: what to do",
    "webp.quality": "Quality",
    "webp.source_extensions": "Types to convert",
    "upscale.model": "Model",
    "upscale.models_dir": "Folder of your models",
    "upscale.scale": "Scale factor",
    "upscale.output_format": "Format of the enlarged picture",
    "upscale.tile": "Tile size",
    "upscale.gpu_id": "GPU",
    "upscale.threads": "upscayl threads",
    "upscale.parallel": "Pictures at the same time",
    "upscale.post_preset": "Preset after the enlargement",
    "upscale.max_long_side": "Do not enlarge above (pixels)",
    "upscale.route": "Select the method for each picture",
    "upscale.timeout_min": "Maximum time for each picture (minutes)",
    "videos.codec": "Video format",
    "videos.crf": "Quality and size (CRF)",
    "videos.preset": "Speed",
    "videos.smart_skip": "Skip the videos that are ready",
    "videos.extensions": "Video types",
    "videos.timeout_min": "Maximum time for each video (minutes)",
    "imaging.limits.memory": "Memory",
    "imaging.limits.map": "Mapped memory",
    "imaging.limits.disk": "Temporary disk",
    "imaging.limits.time": "Time for each call (seconds)",
    "imaging.limits.width": "Maximum width",
    "imaging.limits.height": "Maximum height",
    "imaging.limits.area": "Maximum area",
    "imaging.triage.min_long_side": "Small picture: below (pixels)",
    "imaging.triage.blank_stddev": "Blank picture: variation below",
    "imaging.triage.blur_detail": "Blurred picture: fine detail below",
    "imaging.triage.pixel_art_max_colors": "Pixel art: maximum number of colors",
    "imaging.triage.dhash_distance": "Duplicates: maximum distance",
    "imaging.presets": "Your presets",
    "imaging.apply.preset": "Preset to apply",
    "imaging.apply.folders": "Only in these folders",
    "imaging.normalize.profiles": "Preset of each folder",
    "compare.source_a": "First folder",
    "compare.source_b": "Second folder",
    "ports.source_dir": "Folder of the ports",
    "ports.output_dir": "Where to write the launchers",
    "ports.windows_runner": "Program for Windows games",
    "ports.enable_gamemode": "Use GameMode",
    "ports.enable_mangohud": "Use MangoHud",
    "ports.windows_extensions": "Types of Windows programs",
    "ports.windows_environment": "Environment variables",
    "compress.delete_original": "Move the original after the check",
    "compress.output_dir": "Output folder",
    "compress.rvz_compression": "RVZ method",
    "compress.rvz_level": "RVZ level",
    "compress.psp_format": "Format for PSP",
    "compress.dvd_codec": "Compression of DVD CHD files",
    "compress.verify_level": "Check",
    "compress.timeout_min": "Maximum time for each game (minutes)",
    "catalog.full_hash_max_mb": "Full hash up to (MB)",
    "catalog.system_aliases": "Names of your folders",
    "catalog.ignore_dirs": "Folders to skip",
    "catalog.ignore_extensions": "Extensions to skip",
    "catalog.ignore_files": "Files to skip",
    "safety.breaker.enabled": "Stop when all files fail",
    "safety.breaker.max_consecutive_errors": "Errors in sequence before the stop",
    "safety.breaker.max_error_ratio": "Ratio of errors before the stop",
    "safety.breaker.min_errors": "Minimum number of errors",
    "safety.breaker.steps": "Values for each step",
    "tools": "Location of each program",
}


def labelled_schema() -> dict[str, Any]:
    """The JSON Schema of the configuration, with a `label` in each field (the screen comes from
    it)."""
    schema: dict[str, Any] = ConfigSchema.model_json_schema(by_alias=True)

    def walk(spec: dict[str, Any], prefix: str) -> None:
        for key, prop in spec.get("properties", {}).items():
            dotted = prefix + key
            if "$ref" in prop:
                walk(schema["$defs"][prop["$ref"].rsplit("/", 1)[1]], f"{dotted}.")
            else:
                prop["label"] = LABELS.get(dotted, key)

    walk(schema, "")
    # Calculated on the computer (default_factory): the JSON Schema does not have it.
    schema["$defs"]["GlobalConfig"]["properties"]["threads"]["default"] = default_threads()
    return schema

# Steps

[← All guides](../README.md#guides)

A step is one task. Seven steps are automatic: `emupipeline --pipeline` runs them. The other seven steps are manual: you select them, because they take a long time or need your decision.

| Step | Name in the terminal | Automatic | Needs |
|---|---|---|---|
| [Split DAT](steps-roms.md#split-dat) | `dat_split` | Yes | DAT |
| [Validate ROMs](steps-roms.md#validate-roms) | `validate_roms` | No | DAT, ROMs |
| [Organize ROMs](steps-roms.md#organize-roms) | `rom_manager` | Yes | DAT, ROMs |
| [Compress ROMs](steps-roms.md#compress-roms) | `compress_roms` | Yes | Disc images |
| [Compare folders](steps-roms.md#compare-folders) | `compare_folders` | No | Two folders |
| [Organize pictures](steps-images.md#organize-pictures) | `organize_images` | Yes | DAT, loose pictures |
| [Image triage](steps-images.md#image-triage) | `image_triage` | No | Pictures |
| [Enlarge pictures](steps-images.md#enlarge-pictures) | `upscale_images` | No | Pictures |
| [Apply a preset](steps-images.md#apply-a-preset) | `image_presets` | No | Pictures |
| [Normalize pictures](steps-images.md#normalize-pictures) | `image_normalize` | No | Pictures |
| [Convert to WebP](steps-images.md#convert-to-webp) | `convert_webp` | Yes | Pictures |
| [Optimize videos](steps-media.md#optimize-videos) | `optimize_videos` | Yes | Videos |
| [Make gamelist.xml](steps-media.md#make-gamelistxml) | `generate_metadata` | Yes | DAT, ROMs |
| [Make port launchers](steps-media.md#make-port-launchers) | `ports_launchers` | No | Port games |

`emupipeline --list-steps` shows this list. Before version 5.1, the steps had numbers. If you type an old number, EmuPipeline tells you the name.

## The recommended order

This is the recommended order. The gray steps are manual.

```mermaid
flowchart LR
    subgraph ROMS["ROMs"]
        direction TB
        S1["Split DAT"] --> S3["Validate ROMs"] --> S2["Organize ROMs"] --> S12["Compress ROMs"]
    end
    subgraph PICS["Pictures"]
        direction TB
        S5["Organize pictures"] --> S15["Triage"] --> S7["Enlarge"] --> S13["Preset"] --> S16["Normalize"] --> S6["WebP"]
    end
    subgraph END["Videos and list"]
        direction TB
        S8["Optimize videos"] --> S9["gamelist.xml"]
    end
    ROMS --> PICS --> END

    classDef manual fill:#8b949e,color:#000
    class S3,S15,S7,S13,S16 manual
```

Compare folders and Make port launchers do not depend on the other steps.

You can change the order in the [Control Center](control-center.md#the-order-of-the-steps) and save it as a favorite. In the terminal:

```bash
emupipeline favorites save "Pictures" --steps organize_images,upscale_images,convert_webp
emupipeline --favorite "Pictures" --dry-run   # run the favorite as a simulation
```

## The three modes

| Mode | Terminal | Control Center | Changes files? | Result |
|---|---|---|---|---|
| Simulation | `--dry-run` | **Simular** | No | The log shows what the step would do. |
| Audit | `--audit` | **Auditar** | No | The log, and a report with each planned action. |
| Real run | *(none)* | **Executar** | **Yes** | The real result. |

Use this procedure for a new library:

1. Do a simulation. Read the log.
2. Do an audit. Open `audit_report.html` in the reports folder.
3. Read the list of actions, and look carefully at the files that will be replaced.
4. Do the real run.

In a simulation, the game list cannot show the ROMs that are not copied yet. Thus the first simulation can show less than the real run.

## If a step fails

| Command | Result |
|---|---|
| `emupipeline --pipeline` | It stops at the first error. |
| `emupipeline --pipeline --continue-on-error` | It writes the error in the log and runs the next step. |
| Menu, option `99` | It asks you if it must continue. |

In the Control Center, use the option **Se um step falhar**.

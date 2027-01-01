# Steps

[← All guides](../README.md#guides)

A step is one task. Seven steps are automatic: `emupipeline --pipeline` runs them. The other seven steps are manual: you select them, because they take a long time or need your decision.

| Number | Step | ID | Automatic | Needs |
|---|---|---|---|---|
| 1 | [Split DAT](steps-roms.md#1-split-dat) | `dat_split` | Yes | DAT |
| 2 | [Organize ROMs](steps-roms.md#2-organize-roms) | `rom_manager` | Yes | DAT, ROMs |
| 3 | [Validate ROMs](steps-roms.md#3-validate-roms) | `validate_roms` | No | DAT, ROMs |
| 4 | [Compare folders](steps-roms.md#4-compare-folders) | `compare_folders` | No | Two folders |
| 5 | [Organize pictures](steps-images.md#5-organize-pictures) | `organize_images` | Yes | DAT, loose pictures |
| 6 | [Convert to WebP](steps-images.md#6-convert-to-webp) | `convert_webp` | Yes | Pictures |
| 7 | [Enlarge pictures](steps-images.md#7-enlarge-pictures) | `upscale_images` | No | Pictures |
| 8 | [Optimize videos](steps-media.md#8-optimize-videos) | `optimize_videos` | Yes | Videos |
| 9 | [Make gamelist.xml](steps-media.md#9-make-gamelistxml) | `generate_metadata` | Yes | DAT, ROMs |
| 11 | [Make port launchers](steps-media.md#11-make-port-launchers) | `ports_launchers` | No | Port games |
| 12 | [Compress ROMs](steps-roms.md#12-compress-roms) | `compress_roms` | Yes | Disc images |
| 13 | [Apply a preset](steps-images.md#13-apply-a-preset) | `image_presets` | No | Pictures |
| 15 | [Image triage](steps-images.md#15-image-triage) | `image_triage` | No | Pictures |
| 16 | [Normalize pictures](steps-images.md#16-normalize-pictures) | `image_normalize` | No | Pictures |

The numbers 10 and 14 are not used. `emupipeline --list-steps` shows this list.

## The recommended order

The number of a step is its name, not its position. This is the recommended order. The gray steps are manual.

```mermaid
flowchart LR
    subgraph ROMS["ROMs"]
        direction TB
        S1["1. Split DAT"] --> S3["3. Validate ROMs"] --> S2["2. Organize ROMs"] --> S12["12. Compress ROMs"]
    end
    subgraph PICS["Pictures"]
        direction TB
        S5["5. Organize pictures"] --> S15["15. Triage"] --> S7["7. Enlarge"] --> S13["13. Preset"] --> S16["16. Normalize"] --> S6["6. WebP"]
    end
    subgraph END["Videos and list"]
        direction TB
        S8["8. Optimize videos"] --> S9["9. gamelist.xml"]
    end
    ROMS --> PICS --> END

    classDef manual fill:#8b949e,color:#000
    class S3,S15,S7,S13,S16 manual
```

Steps 4 and 11 do not depend on the other steps.

You can change the order in the [Control Center](control-center.md#the-order-of-the-steps) and save it as a favorite. In the terminal:

```bash
emupipeline favorites save "Pictures" --steps 5,7,6   # save the steps in this order
emupipeline --favorite "Pictures" --dry-run           # run the favorite as a simulation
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

In a simulation, step 9 cannot list the ROMs that step 2 did not copy yet. Thus the first simulation can show less than the real run.

## If a step fails

| Command | Result |
|---|---|
| `emupipeline --pipeline` | It stops at the first error. |
| `emupipeline --pipeline --continue-on-error` | It writes the error in the log and runs the next step. |
| Menu, option `99` | It asks you if it must continue. |

In the Control Center, use the option **Se um step falhar**.

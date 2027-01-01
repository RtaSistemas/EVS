# Recover files

[← All guides](../README.md#guides)

A step does not delete a file that it replaces. It moves the file to a hidden folder, `.emupipeline-original/`, next to the new file:

```text
roms/psx/game.iso   →   roms/psx/.emupipeline-original/20261204-153012-a1b2c3/files/game.iso
```

The file stays on the same disk. ES-DE 3.1.0 and newer does not show this folder, because it contains the file `noload.txt`. Do not delete that file.

```mermaid
flowchart LR
    A["A step makes<br/>the new file"] --> B{"Can it read all<br/>of the new file?"}
    B -- No --> C["Keep the old file.<br/>Show an error."]
    B -- Yes --> D["Move the old file to<br/>.emupipeline-original"]
    D --> E["Restore:<br/>the old file comes back"]
    D --> F["Purge:<br/>the disk space becomes free"]
```

> **The disk space is not free yet.** The kept files use space until you purge them.

## Undo in the Control Center

![The Results area, with the kept files and the reports](images/results.webp)

- Immediately after a run: click **↩ Desfazer** below the progress.
- Later: open **Resultados**, find the run, and click **Restaurar**. The window shows what will come back.
- To free the disk space: type the number of days and click **Apagar…**. The window shows the space first. `0` deletes all the kept files.

## Undo in the terminal

1. Show the runs that have kept files:

   ```bash
   emupipeline trash list
   ```

2. Do a test with the ID of the run. This does not move a file:

   ```bash
   emupipeline trash restore 20261204-153012-a1b2c3 --dry-run
   ```

3. Put the files back:

   ```bash
   emupipeline trash restore 20261204-153012-a1b2c3
   ```

## Free the disk space

> **Warning:** This deletes the kept files permanently. You cannot put them back.

```bash
emupipeline trash purge --older-than 30 --dry-run   # show what it will delete
emupipeline trash purge --older-than 30             # delete the runs older than 30 days
```

## What occurs in special cases

| Case | Result |
|---|---|
| The run made a file with another name (`sf2.png` → `sf2.webp`). | The new file goes to the kept files, and the old file comes back. |
| You changed the new file after the run. | It is a conflict. Your file stays. To replace it, add `--replace-existing`. |
| Another file has the same name in the folder. | It is a conflict. The file stays. To replace it, add `--replace-existing`. EmuPipeline then keeps that file also. |
| Two steps of one run changed the same file. | The first version comes back: the file as it was before the run. |
| The kept file changed on the disk. | EmuPipeline does not move it (the SHA-256 is different). |
| One file cannot come back (for example, no permission). | The other files come back. The exit code is 1. Correct the cause and restore again. |
| The disk is not connected. | `trash list` tells you. Connect the disk and try again. |
| A line of `manifest.jsonl` is damaged. | EmuPipeline tells you how many lines it skipped. The other files come back. |

`trash` also finds the runs of older versions, which used `.emupipeline-trash/` and `~/.local/share/emupipeline/trash/`.

## Other protections

- **One run at a time.** A real run, a restore, and a purge lock the library. A second one stops and tells you who has the lock. If a process crashes, the lock goes away.
- **Free space.** Before it writes each file, a step checks that 1 GB stays free. If not, the step stops and tells you how much space it needs.
- **Many errors.** If most files fail (for example, a program is missing), the step stops. The limits are in `safety.breaker`.

# WORK ORDER EVS-WO-008: Fetch DAT files, then pack what was downloaded

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `9cb090d` (2026-12-06) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | English. At the time of this order, the other documents and the panel were in Portuguese. All is in English since D41. |
| Rules | D13, D14, D15 (every test is born red; mutation gate stays at zero). |
| Version | v1 (2026-12-06) |
| **Status** | **Done except Redump and upload (2026-12-06).** The panel card for DATs and the pack is T4 (done). The real source URLs are unverified from the build sandbox: run `emupipeline dats check` with internet. |

## Open items (2026-12-10)

1. **Owner:** run `emupipeline dats check` on a machine with internet. The GitHub URLs and the MAME file pattern (`mame<version>lx.zip`) were never reached from the build sandbox; nothing was downloaded for real.
2. **Waiting for the owner's go-ahead:** Redump source, and `archive upload` to the Internet Archive (official `ia` CLI, the owner's account; never from the sandbox). The owner also checks the redistribution terms first.

## Owner decision (2026-12-06)

"Can we fetch DAT files the same way we fetch the AppImages? When that is ready I want to back up everything we fetched from the net to the Internet Archive." Sources: FBNeo, MAME, libretro. The owner will check licensing; follows the proposed order.

## Order of work

1. **T0 — shared download.** `tools/sources.download_file` (HTTPS only, `.part` then rename) and `latest_asset`; the tool installer uses it (D14).
2. **T1 — `dats/`.** Sources in `dats/manifest.py`; `DatStore.fetch` validates (root tag, parses, at least one game), keeps every superseded version in `versions/`, registers in `dats.lock.json`; refuses without space and during another run.
3. **T2 — `archive pack`.** Local only: manifest, `SHA256SUMS`, README stating that the pack grants no license; hard links when possible; verified before and after.
4. **T3 — docs and gate.** D25, README, CHANGELOG, mutation gate with `dats/store.py` and `archive/pack.py` at zero survivors.
5. **T4 — panel.** `GET /api/dats`; `POST /api/dats/fetch` and `POST /api/archive/pack` run the same terminal commands as subprocesses (`command_jobs` kinds `dats-fetch`, `archive-pack`; names and text validated, nothing else reaches the command line). Card with a table (source, file, version, games, date, state) and two forms.
6. **Later, only on the owner's go-ahead:** Redump source; panel card; `archive upload` (official `ia` CLI, the owner's own account; never from the sandbox).

## Definition of Done

- [x] `dats fetch` refuses what is not a DAT and never overwrites without keeping the old version.
- [x] `archive pack` verifies sources before and the pack after; nothing leaves the machine.
- [x] Mutation gate at zero with the two new modules.
- [x] The panel does what the terminal does for DATs and the pack (D24).
- [ ] `dats check` confirmed with internet by the owner.

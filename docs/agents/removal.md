# Batch Removal (the one derivation)

One **Removal** over one or more **Installed Items** across any **Source** is simulated, previewed and executed from one **Removal Facts** record. The window and the helper are the two adapters: each gathers the per-Source reads and calls the same pure derivation. No batch merge rule lives anywhere else.

## The seams

- **Window:** `core/batch_planning.py` `plan_batch_removal(backends, items, mode, keep, ...)` gathers `_read_sources` (APT `simulate_many` with the Desktop Metapackage keep, Snap `simulate` per item, Flatpak `simulate` plus `unused_refs_for`, file `simulate`), calls `derive_removal`, projects the `Preview`, and adds the window-only **Leftover User Data** and **Left-behind Entries** (via `_footprint`). The public entry point is still `core/planning.plan_removal`.
- **Helper:** `helper/batch_prepare.py` `prepare_batch(run)` re-reads each Source (lock, package health, installed items, the same simulations, fresh unused refs, file `_inspect` as the user), calls the same `derive_removal`, checks Protected Items/used-by/cannot-remove/cleanup files/user data, compares the opaque fingerprint, and returns `PreparedBatch(facts, snapd, snap_backend, user_data)`. `helper/batch_remove.py` executes from `facts.execution` and the facts' properties (`apt_expected`, `kept_names`, `previewed_apt`, `all_labels`, `item_details`). `PreparedBatch` has no pass-through properties.
- **Plan:** `helper/protocol.py` `plan_from_preview` uses `model.item_identity(i).target`; `Plan.targets` are `(source.wire, key, per_user)`. A system and a user Flatpak of one ref are distinct. `parse_plan`/`_multi_plan` validate shape only; the wire carries no facts, only the opaque 64-hex fingerprint.

## The records (`core/removal.py`)

- `RemovalRequest(items, mode, keep)`.
- `SourceReads(apt=AptRead(simulation, warnings), snap=SnapRead(simulations, old_revisions), flatpak=FlatpakRead(simulations, unused_refs), files=FileRead(simulations))`; the mappings are keyed by `ItemIdentity`.
- `RemovalFacts`: selected, orphans/kept/dependents, space, files/cleanup files, Cleanup Steps, warnings, Protected hits, `used_by`/`used_by_items`, `cannot_remove`/items, `ExecutionFacts`, fingerprint. Properties: `apt_expected`, `kept_names`, `previewed_apt`, `all_names`, `all_labels`, `item_details`.
- `ExecutionFacts`: APT targets, Snap targets (content consumers first), Flatpak system/user (apps before runtimes), file targets, unused refs.
- `derive_removal` is pure: no I/O, no privilege work, no History. It owns the Snap/Flatpak/file rules, cleanup-file dedupe and space, the Cleanup Steps (`apt_cleanup_steps`, `snap_cleanup_steps`, `file_cleanup_steps`, `flatpak_cleanup_steps`), the Protected check and the fingerprint.
- `core/fingerprint.py` has one shape for one or many items: sorted `[source.wire, ItemIdentity.key, ItemIdentity.per_user, version]`, plus mode, orphan/kept/dependent names and versions, size class, files, unused refs and APT step candidates. The `Preview` carries the digest; `plan_from_preview` uses it (the fallback is only for hand-built Previews).
- `core/model.py` `ItemIdentity(source, key, per_user)`, `item_identity` (Flatpak ref + `per_user`, file path, or name), and `item_data_names` (own name, launcher IDs, window classes).

## Order and boundaries

- Execution: APT, Snap (consumer before provider), Flatpak system then user (app before runtime), files, then the ticked Cleanup Steps and user data. Fail-fast; a failed or skipped Cleanup Step never changes the Removal's `done`; a fingerprint mismatch is `abandoned` with nothing changed.
- The derivation does not read the home, scan Left-behind Entries, validate user-data paths, re-check the lock/health, or touch the system. Those stay in the window/helper adapters.
- `Preview` is the window projection: selected, orphans, kept, dependents, space, Protected hits, warnings, leftovers, files, cleanup files, `cannot_remove`, `used_by`, Cleanup Steps, fingerprint. The helper's result line and History are projections of the same facts.

## Tests

- `tests/core/test_removal_derivation.py`: hand-built `SourceReads`; cross-Source merge, used-by subtraction, cleanup dedupe/space, step assembly, refusals, Snap/Flatpak order, identity/fingerprint.
- `tests/core/test_batch_removal_preview.py`: the window seam (`plan_removal` with a sequence) and the fingerprint/source identity.
- `tests/helper/test_helper_batch_removal.py`: the helper process (`run_helper`), cross-Source success, fail-fast, fingerprint mismatch, cancel, Snap/Flatpak order.
- `tests/core/test_fingerprint.py`, `tests/core/test_leftover_user_data.py`, `tests/ui/test_batch_ui_text.py`, `tests/ui/test_multiselect_gtk.py`.
- Fixtures: see `docs/agents/testing.md`.

ADRs 0001 (helper re-simulates, opaque fingerprint) and 0004 (one fail-fast batch Operation). `GLOSSARY.md` defines Removal, Preview, Removal Facts and Cleanup Step.

# Coding standards (review)

This file is read during review, not implementation. `AGENTS.md` is the implementation map; `GLOSSARY.md` is the domain language; `docs/adr/` holds the architectural decisions. The `code-review` smell baseline is a set of judgement calls; the repo rules and these contracts override it.

## The batch Removal contracts

- **One derivation.** `core/removal.py` `derive_removal` is the only batch Removal rule. The window (`batch_planning.plan_batch_removal`) and the helper (`batch_prepare.prepare_batch`) gather reads and project it; neither re-derives nor carries a second merge rule.
- **Projections read the facts.** `PreparedBatch` is `facts` plus the live handles (`snapd`, `snap_backend`) and `user_data`. The executor reads `facts.execution`, `facts.apt_expected`, `facts.kept_names`, `facts.previewed_apt`, `facts.all_labels` and `facts.item_details` directly. A new field must be derived from the facts or be a live handle; if it only forwards a fact, use the fact.
- **No replacement pass-through.** Do not add pass-through properties or copied fact sets to `PreparedBatch`, `Preview` or the result line. The deletion test: removing the wrapper should not leave a second source of the same rule.
- **One fingerprint shape.** `fingerprint` uses sorted `[source.wire, ItemIdentity.key, ItemIdentity.per_user, version]` for one or many items; the `Preview` carries the digest; the plan wire stays an opaque 64-hex. Do not add facts to the wire format.
- **Identity.** `ItemIdentity` includes the Flatpak installation (`per_user`). Selection, plan targets, the fingerprint, batch lookup and Leftover User Data matching read it. A system and a user Flatpak of one ref are distinct.
- **Boundaries.** The derivation is pure: no I/O, no privilege work, no History. Leftover User Data, Left-behind Entries, lock/health checks, user-data path checks and the per-user child stay in the window/helper adapters.
- **Execution order.** APT, Snap (content consumers first), Flatpak system then user (apps before runtimes), files; fail-fast; Cleanup Steps never change the Removal's `done`. `facts.execution` is the order.
- **Tests at public seams.** The derivation with hand-built `SourceReads`; the window `plan_removal`; the helper process `run_helper`; no root and no real system. Do not test internals or add a second seam.
- **Release.** Review feature commits before release, so do not flag them for lacking a version bump, tag or `.deb`. After review fixes are committed, every application change (`karmel/`, `data/`, `debian/`, `pyproject.toml`) bumps, tags and publishes the `.deb` per `docs/agents/packaging.md`; docs, CI and tests do not. The full suite is `python3 -m pytest`; `ruff check` is the lint.

## Review method

- Verify the spec's settled interfaces against the diff. An implemented-but-different shape is a finding even when the tests pass.
- Prefer the deletion test: deleting the module should concentrate complexity in the projection or executor, not leave a second copy.
- Start from the diff, the spec and these standards; read only files the diff touches, targeted to the finding, not the whole tree. The implementation agent has already run the suite.

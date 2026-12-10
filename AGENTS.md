## Agent skills

### Issue tracker

Issues live in GitHub Issues on `basemnassar11/ubuntu-pm-karmel` (via `gh`). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.

## Project layout and tests

Karmel is a Python 3 package, `karmel/`, in three layers plus a privileged helper. Python-apt, PyGObject, GTK4 and libadwaita come from Ubuntu packages (no virtualenv, no pip installs).

- `karmel/backends/`: one module per **Source** behind `SourceBackend` (`base.py`: `is_available`, `list_items`, `simulate`, `execute`). Today: `apt.py`, `snap.py` (snapd REST API over `/run/snapd.socket`, stdlib only), `appimage.py` (magic-byte detection; extra folders from `karmel/preferences.py`), `manual.py` (`/opt` dirs, `/usr/local`, unowned launchers; ownership read from dpkg `.list` files), `file_removal.py` (`FilePlanner`: what an AppImage or Manual Install Removal takes, as `Simulation.files` and `cleanup_files`; launchers a package owns are never touched, icons only when no remaining launcher names them, bundled uninstall scripts never offered, `/usr/local` reports `cannot_remove`), `flatpak.py` (libflatpak via `gir1.2-flatpak-1.0`; `simulate` reports apps still using a runtime as `in_use_by`, which refuses the Removal, and `unused_refs` (libflatpak's unused-refs check in the removed ref's own installation), which planning turns into the "unused runtimes" Cleanup Step; takes an installations provider so tests inject fakes, and reports unavailable when the library or any installation is missing). Shared helpers: `desktop_entry.py`, `filefacts.py`, `userdata.py` (read-only listing and sizing of per-app folders in the user's home), `left_behind.py` (read-only scan for **Left-behind Entries**: dangling systemd links, autostart entries and `mimeapps.list` associations; root and home are parameters, so tests scan a fixture tree; skips masks, dpkg-owned paths and deb-systemd-helper links; `plan_removal(system_root=...)` adds it as a Cleanup Step for any Source). Backends read facts; they do not classify or rate.
- `karmel/core/`: no GUI, no root, no I/O beyond the backends. `model.py` (types), `classification.py` (**Application** vs **System Component**), `inventory.py` (`scan()` merges backends; an unavailable Source is noted and skipped), `browse.py` (search, Source and Trust Rating filters, sort; `View` in, items out), `trust.py` (the Trust rules table `RULES` plus `rate()`), `checksums.py` (dpkg md5sums verification, the per-package-version cache and idle I/O priority; scan marks APT items "Checking…" and `Inventory.apply_checksums` takes in the results), `leftovers.py` (**Leftover User Data**: exact-name matches, never shared between items; read-only). `protected.py` (the Protected Item rules table `RULES` plus `check()` over a removal set, with `MachineFacts` for what is active on this machine), `planning.py` (`plan_removal` builds the Preview, refuses Protected hits, handles Desktop Metapackages). `karmel/machine_facts.py` reads `MachineFacts` off the real machine, since the core does no I/O.
- `karmel/ui/`: thin GTK4/libadwaita layer over the core. Long work runs on a worker thread (`scan_worker.py`) and reports back on the GLib main loop. `checksum_worker.py` runs the verification after a scan. Row, details-pane and sort-menu text live in `row_text.py` and `details_text.py` so they need no widgets.
- `karmel/helper/`: the one-shot pkexec helper (ADR 0001); empty until its ticket.
- `karmel/i18n.py`: `from karmel.i18n import _`; wrap every UI string. Use start/end alignment and margins, never left/right (RTL).

Run the app with `python3 -m karmel`. Run the tests with `python3 -m pytest` (config in `pyproject.toml`).

Tests mirror the layers under `tests/` and drive public seams, not internals. The APT tests use the real python-apt backend on a fixture APT root: `tests/support/apt_root.py` builds a fake dpkg status, `Packages` lists, `extended_states`, the installer's initial status and `.list`/`.desktop` files in a temp dir, and the `apt_root` fixture (`tests/conftest.py`) hands one out. Describe a machine with `apt_root.add_installed(...)` and `add_available(...)` (give `add_installed(..., repos=(Repo(...),))` to say which repositories offer a deb), then `AptBackend(apt_root.build())`. Snap tests run the real `SnapBackend` against `tests/support/fake_snapd.py`, a fake snapd serving the read API on a temp Unix socket (`snapd` fixture; `add_old_revision` adds a disabled revision, `connect(..., slot_snap=)` a content link). The Flatpak tests drive the real backend with fakes shaped like libflatpak objects (`tests/support/fake_flatpak.py`), since the library may not be installed. AppImage and Manual Install tests read a fixture filesystem tree built by `tests/support/fs_tree.py` (the `fs` fixture): `fs.appimage(...)`, `fs.directory(...)`, `fs.launcher(...)`, `fs.dpkg_owns(...)`. Runtime Ubuntu packages are listed in `pyproject.toml` under `[tool.karmel]`. The window smoke test runs `python3 -m karmel --smoke-test` under `xvfb-run`, so it never opens a window on the desktop and is skipped without xvfb. Tests never need root and never touch the real system.

Keep every file under about 20 KB (the pre-commit hook rejects larger ones); split at natural seams.

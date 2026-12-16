# Tests and fixtures

The suite is `python3 -m pytest` (config in `pyproject.toml`). It mirrors the layers under `tests/` and drives public seams, not internals. Tests never need root and never touch the real system; the VM scenarios are the only real removals.

## Seams

- **Core:** `plan_removal` / `derive_removal` (the window projection) and the Cleanup Step builders.
- **Helper process:** `python -m karmel.helper` in test mode, driven through `tests/support/helper_run.py` (`run_helper`, `preview_plan`, `plan_json`). Test mode sets `KARMEL_HELPER_TEST_ROOT`, `..._SNAPD`, `..._FLATPAK`, `..._HOME`, `..._TOOLS`; it never starts pkexec or runs as root.
- **Window:** the pure text modules; the GTK dialogs under `xvfb-run` (the smoke test runs `python3 -m karmel --smoke-test`).
- **Details:** the Details pane reads fresh `MachineFacts` through its injectable reader seam (`DetailsPane(..., read_machine_facts=...)`); tests pass fixture facts and never read the host.

## Fixtures

- **`apt_root`** (`tests/conftest.py`): `tests/support/apt_root.py` builds a fake dpkg status, `Packages` lists, `extended_states`, the installer's initial status and `.list`/`.desktop` files in a temp dir. Describe a machine with `apt_root.add_installed(...)`, `add_available(...)`, `add_files(...)`, then `AptBackend(apt_root.build())`. `tests/support/test_apt_root.py` tests the fixture.
- **`snapd`**: `tests/support/fake_snapd.py` serves the read API on a temp Unix socket; `add_snap`, `add_old_revision`, `connect(..., slot_snap=)`, `fail`, `busy`, `ignores_removal`; records remove POSTs in `posts`/`snapshots`. `tests/support/snap_helper.py` runs the helper against it.
- **Flatpak:** `tests/support/fake_flatpak.py` provides `FakeInstallation`, `FakeRef`, `FakeRemote`, `state_providers`, `RUNTIME_METADATA`; the real `FlatpakBackend` is driven by those fakes. The helper's fake libflatpak is selected by `KARMEL_HELPER_TEST_FLATPAK`/`..._MODULE`.
- **`fs`**: `tests/support/fs_tree.py` builds a fixture root/home; `fs.appimage`, `fs.directory`, `fs.launcher`, `fs.file`, `fs.symlink`, `fs.dpkg_owns`. The `user_home` fixture is on a real filesystem under `.karmel-test-tmp/` so `Gio.File.trash` works (not `/tmp`/tmpfs).
- **Reinstall:** `tests/support/reinstall_run.py`; dialogs: `tests/support/dialog_flow_driver.py`/`preferences_driver.py` (their `gi.require_version` before imports is deliberate).
- **UI:** `tests/ui/test_smoke.py`, `test_multiselect_gtk.py` and `test_ui_hardening.py` use `xvfb-run`; the pure text tests do not.
- **VM:** `tests/vm/provision.sh` plus `tests/vm/scenarios/*.sh` (source `tests/vm/lib.sh`; adding a file adds a scenario, and `tests/vm/test_scenarios.py` picks it up). `tests/vm/test_harness.py` checks the harness without a VM; `scripts/vm-test.sh` creates and destroys the VM. Skipped when LXD is unavailable (no `lxc` or `lxc info` fails).

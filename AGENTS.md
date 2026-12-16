## Agent skills

### Issue tracker

Issues live in GitHub Issues on `basemnassar11/karmel` (via `gh`). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.

### Releases

Every application change (`karmel/`, `data/`, `debian/`, `pyproject.toml`) bumps, tags and publishes the `.deb`; the exact steps and `scripts/release.sh` are in `docs/agents/packaging.md`.

### Removal pipeline

The batch Removal Facts, the window/helper projections, identity/fingerprint and the batch tests: see `docs/agents/removal.md`.

### Testing

The seams, fixtures and VM scenarios: see `docs/agents/testing.md`.

### Layers and operations

Backends, core and UI: see `docs/agents/layers.md`.
The privileged helper, per-Source Removal paths, Repair and per-user work: see `docs/agents/helper.md`.
History and Reinstall: see `docs/agents/history-reinstall.md`.

## Project layout

Karmel is a Python 3 package, `karmel/`, in three layers plus a privileged helper. Python-apt, PyGObject, GTK4 and libadwaita come from Ubuntu packages (no virtualenv, no pip installs).

- `karmel/backends/`: one module per **Source** behind `SourceBackend` (`base.py`: `is_available`, `list_items`, `simulate`, `execute`), plus shared read-only helpers. Backends read facts; they do not classify or rate. See `docs/agents/layers.md`.
- `karmel/core/`: no GUI, no root, no I/O beyond the backends. Model, inventory, browse, Trust Rating, checksums, Leftover User Data, Protected Items, planning, Repair, Reinstall and Removal Facts. See `docs/agents/layers.md` and `docs/agents/removal.md`.
- `karmel/ui/`: thin GTK4/libadwaita layer over the core; row, details-pane and other text modules stay widget-free for tests. See `docs/agents/layers.md`.
- `karmel/helper/`: the one-shot pkexec helper, the security boundary: protocol, channel, shared `Run`/ops, APT/Snap/Flatpak/file Removal, Cleanup Steps, Left-behind Entries, Repair, per-user work and History. See `docs/agents/helper.md` and `docs/agents/history-reinstall.md`.
- `karmel/launcher.py`, `data/polkit/`, `data/karmel-helper`, `scripts/dev-install-helper.sh`: helper launch, policy and development install. See `docs/agents/helper.md`.
- `karmel/history.py`, `karmel/core/reinstall.py` and the Reinstall dialogs. See `docs/agents/history-reinstall.md`.
- `karmel/i18n.py`: `from karmel.i18n import _`; wrap every UI string. Use start/end alignment and margins, never left/right (RTL). See `docs/agents/layers.md`.

Run the app with `python3 -m karmel`. Run the tests with `python3 -m pytest` (config in `pyproject.toml`; the full suite takes about 3 minutes, so allow a 300-second timeout); the seams, fixtures and VM scenarios are in `docs/agents/testing.md`.

Keep every file under about 20 KB (the pre-commit hook rejects larger ones); split at natural seams.

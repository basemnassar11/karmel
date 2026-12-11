# Packaging (the .deb)

`debian/` builds one architecture-independent package, `karmel`, with `dpkg-buildpackage -us -uc -b` (no root: `Rules-Requires-Root: no`; native format, version = `pyproject.toml`'s). Output lands in the parent directory; `.gitignore` covers what debhelper leaves in `debian/`. Never `dpkg -i` it on a dev machine: installing is tested by the VM scenario `tests/vm/scenarios/deb_install.sh` (written, not yet run: lxd was not installed), and `tests/test_packaging.py` builds in a temp copy and inspects it with `dpkg-deb`.

`debian/karmel.install` maps the source tree to the installed layout (destinations are directories, so files keep their source names): `karmel/` to `/usr/lib/karmel/karmel` (the launcher `data/karmel` and the helper `data/karmel-helper` both put `/usr/lib/karmel` first on `sys.path`; the helper runs `python3 -I`, which ignores `PYTHONPATH`), `data/karmel` to `/usr/bin`, `data/karmel-helper` to `/usr/libexec/karmel` (the path in `karmel/launcher.py`'s `HELPER_PATH` and in every polkit action's `exec.path`), the policy to `/usr/share/polkit-1/actions`, plus the desktop entry and icon. `scripts/dev-install-helper.sh` installs to the same paths, so a machine has either it or the .deb. Keep the version in `debian/changelog` and `pyproject.toml` the same (a test checks it). No maintainer scripts: dpkg triggers refresh the desktop, icon and polkit caches. There is no `dh-python`, so no `.pyc` files are shipped.

`docs/trust-rating.md` is generated from `RULES`: run `python3 scripts/trust_doc.py` after changing `karmel/core/trust.py` (a test fails otherwise).

## Versioning and GitHub Releases

Every change to the application (`karmel/`, `data/`, `debian/`, `pyproject.toml`) must bump the application version and publish a matching GitHub Release with `karmel_<version>_all.deb` and `SHA256SUMS` attached:

- `.github/workflows/release.yml` runs on every push to `main` touching those paths (and on `workflow_dispatch`). If `v<current_version>` already exists as a tag, it runs `python3 scripts/bump_version.py patch -m "<commit subject>"`, commits `Release v<version> [skip ci]` back to `main`, runs `tests/test_packaging.py` and `tests/test_release.py`, builds the `.deb`, tags `v<version>`, and publishes the GitHub Release via `gh release create`.
- To bump the version manually (e.g. for a minor or major release), run `python3 scripts/bump_version.py [patch|minor|major|X.Y.Z] -m "Summary of changes"`; it keeps `pyproject.toml` and `debian/changelog` in sync, and the workflow releases that version without bumping it again.

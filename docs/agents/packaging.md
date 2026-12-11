# Packaging (the .deb)

`debian/` builds one architecture-independent package, `karmel`, with `dpkg-buildpackage -us -uc -b` (no root: `Rules-Requires-Root: no`; native format, version = `pyproject.toml`'s). Output lands in the parent directory; `.gitignore` covers what debhelper leaves in `debian/`. Never `dpkg -i` it on a dev machine: installing is tested by the VM scenario `tests/vm/scenarios/deb_install.sh` (written, not yet run: lxd was not installed), and `tests/test_packaging.py` builds in a temp copy and inspects it with `dpkg-deb`.

`debian/karmel.install` maps the source tree to the installed layout (destinations are directories, so files keep their source names): `karmel/` to `/usr/lib/karmel/karmel` (the launcher `data/karmel` and the helper `data/karmel-helper` both put `/usr/lib/karmel` first on `sys.path`; the helper runs `python3 -I`, which ignores `PYTHONPATH`), `data/karmel` to `/usr/bin`, `data/karmel-helper` to `/usr/libexec/karmel` (the path in `karmel/launcher.py`'s `HELPER_PATH` and in every polkit action's `exec.path`), the policy to `/usr/share/polkit-1/actions`, plus the desktop entry and icon. `scripts/dev-install-helper.sh` installs to the same paths, so a machine has either it or the .deb. Keep the version in `debian/changelog` and `pyproject.toml` the same (a test checks it). No maintainer scripts: dpkg triggers refresh the desktop, icon and polkit caches. There is no `dh-python`, so no `.pyc` files are shipped.

`docs/trust-rating.md` is generated from `RULES`: run `python3 scripts/trust_doc.py` after changing `karmel/core/trust.py` (a test fails otherwise).

## Versioning, Git Tags, and GitHub Releases

Every change to the application (`karmel/`, `data/`, `debian/`, `pyproject.toml`) must bump the application version, create and push a new git tag (`v<version>`), and publish a matching GitHub Release with `karmel_<version>_all.deb` and `SHA256SUMS` attached:

1. Bump the version with `python3 scripts/bump_version.py [patch|minor|major|X.Y.Z] -m "Summary of changes"` (keeps `pyproject.toml` and `debian/changelog` in sync).
2. Commit the release changes and create a new annotated git tag on that commit: `git tag -a v<version> -m "Karmel <version>"`.
3. When pushing, always push the new git tag along with the branch: `git push origin main --follow-tags` (or `git push origin main v<version>`).
4. `.github/workflows/release.yml` runs on pushes to `main` touching those paths (and on `workflow_dispatch`). When `v<current_version>` already points to `HEAD`, it keeps that tag and version as-is, runs `tests/test_packaging.py` and `tests/test_release.py`, builds the `.deb`, and publishes the GitHub Release via `gh release create`. If `v<current_version>` points to an older commit, it falls back to bumping `patch`, committing `Release v<version> [skip ci]`, and tagging `v<version>`.
   A push whose `HEAD` commit message starts with `Release v` skips the workflow (its own release-commit guard). When the release commit is the push's `HEAD`, trigger the workflow with `gh workflow run release.yml --ref main -f bump=auto`; it sees the tag on `HEAD` and publishes without bumping again.
5. If GitHub Actions is unavailable, build locally (`dpkg-buildpackage -us -uc -b` and `sha256sum karmel_<version>_all.deb > SHA256SUMS` in the parent directory) and publish with `gh release create v<version> ../karmel_<version>_all.deb ../SHA256SUMS --title "Karmel <version>" --generate-notes`.

   `scripts/release.sh [patch|minor|major|X.Y.Z] [summary]` automates steps 1-5: it checks the tree, runs the release and packaging tests, bumps, commits, tags, pushes, dispatches the workflow, waits for it, and falls back to the local build and `gh release create` if Actions is unavailable, skipped, or fails (for example the billing limit).

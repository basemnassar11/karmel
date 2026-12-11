@AGENTS.md

## Releases

Every change to the application (`karmel/`, `data/`, `debian/`, `pyproject.toml`) must bump the version (`python3 scripts/bump_version.py`), create and push a new git tag `v<version>` when pushing, and publish a corresponding GitHub Release with the built `.deb` attached (see `docs/agents/packaging.md`).

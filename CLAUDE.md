@AGENTS.md

## Releases

Every change to the application (`karmel/`, `data/`, `debian/`, `pyproject.toml`) must bump the version (`python3 scripts/bump_version.py`) and publish a corresponding GitHub Release with the built `.deb` attached (automated by `.github/workflows/release.yml`; see `docs/agents/packaging.md`).

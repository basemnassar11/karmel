# Product

<!-- impeccable:product-schema 1 -->

## Platform

desktop

## Users

- **Everyday Ubuntu desktop users** (default **Application** view): people on Ubuntu 24.04 or 26.04 who want to see everything installed on their computer, check whether an item is trustworthy, and remove software safely—including leftover configuration, unused dependencies, and user data—without memorizing terminal commands across multiple package managers.
- **Technical Ubuntu users and power users** (expanded **System Component** view and **Evidence** details): users managing mixed APT, Snap, Flatpak, AppImage, and **Manual Install** setups who want transparent provenance, checksum verification, granular **Cleanup Steps**, **History**, **Repair**, and **Reinstall** controls.

## Product Purpose

Karmel is a native Ubuntu desktop application (GTK4 + libadwaita) that lists all software installed on an Ubuntu machine across every major installation method, rates how trustworthy each **Installed Item** is using local provenance and integrity rules, and removes items safely together with what they leave behind.

Success means users can understand what is on their machine, make informed removal decisions from a clear **Preview** before anything changes, reclaim space without breaking the operating system, and recover from interrupted package states or past removals when needed.

## Positioning

Unlike single-source software centers or raw CLI package managers, Karmel unifies five distinct **Sources** (APT, Snap, Flatpak, AppImage, and **Manual Install**) into one inventory with a transparent, rule-based **Trust Rating** (**Evidence** shown for every firing rule), mandatory pre-change **Preview** with **Protected Item** refusal, per-Operation `pkexec` administrator authorization (no persistent root daemon), and end-to-end cleanup (**Orphaned Dependencies**, **Cleanup Steps**, **Left-behind Entries**, and opt-in **Leftover User Data** moved to Trash).

## Operating Context

- **Environment**: Ubuntu Desktop 24.04 LTS and 26.04 LTS (`docs/adr/0002-minimum-release-24-04.md`), packaged as a `.deb` (`python3-apt`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-flatpak-1.0`, `pkexec`, `polkitd`; `snapd` recommended).
- **Security boundary**: The UI runs unprivileged. Every system-changing **Operation** (**Removal**, standalone **Clean up system**, **Repair**, **Reinstall**) invokes a one-shot root-owned helper via `pkexec` with a dedicated polkit `auth_admin` action (never `_keep`; `docs/adr/0001-one-shot-pkexec-helper.md`). Per-user file operations drop privileges to the invoking user and use the desktop Trash.
- **Core workflows**:
  1. Scan and browse **Installed Items** (search, filter by **Source** and **Trust Rating**, sort, toggle **System Components**, inspect **Evidence** and checksum verification).
  2. Simulate and confirm a **Removal** (**Remove** vs **Remove completely**), reviewing **Orphaned Dependencies**, **Dependent Items**, **Desktop Metapackage** warnings, **Cleanup Steps**, and opt-in **Leftover User Data** before authorization; re-preview if the system changes before confirmation.
  3. Run standalone **Clean up system** across all Sources.
  4. Detect and **Repair** interrupted dpkg/APT states from an in-app banner or failed **Removal**.
  5. Inspect machine-wide **History** and **Reinstall** eligible previously removed items from their original **Source**.
  6. Configure extra AppImage scan folders in Preferences.

## Capabilities and Constraints

- **Supported Sources**: APT, Snap (optional when `snapd` is absent), Flatpak (system and user installations), AppImage (magic-byte detection plus user-configured folders), and **Manual Install** (`/opt`, `/usr/local` read-only/cannot-remove, unowned desktop launchers).
- **Strict domain vocabulary**: All user-facing copy must follow `GLOSSARY.md` (e.g., **Installed Item**, **Source**, **Operation**, **Removal**, **Preview**, **Orphaned Dependency**, **Unused Package**, **Dependent Item**, **Protected Item**, **Leftover User Data**, **Cleanup Step**, **Left-behind Entry**, **Trust Rating**, **Evidence**). Avoid forbidden synonyms listed in `GLOSSARY.md`.
- **Offline-only, zero telemetry**: **Trust Rating** (`Trusted`, `Likely safe`, `Unverified`, `Risky`) is strictly a local heuristic derived from facts Sources already provide (`docs/trust-rating.md`); nothing is sent over the network, and it must never be presented as a malware scan.
- **Safety invariants**: **Protected Items** are never removed; **Leftover User Data** is never deleted unless explicitly ticked (except Snap's `~/snap/<name>`, which snapd deletes itself with a snapshot backup per `docs/adr/0003-snap-remove-deletes-user-data.md`); bundled uninstall scripts are never offered; `/usr/local` is never removed.
- **Licensing & distribution**: GPL-3.0-or-later; distributed as a native Ubuntu `.deb` using system Python and Ubuntu packages (no virtualenv or PyPI runtime dependencies).
- **Undecided facts**: Final application icon / visual identity mark is not yet finalized.

## Brand Commitments

- **Name & App ID**: Karmel (`io.github.basemnassar11.Karmel`).
- **Voice**: Plain, transparent, calm, and factual—explaining exactly what will happen, why a rating applies, and why an action is refused or protected, without jargon or alarmism.
- **Assets**: `data/io.github.basemnassar11.Karmel.svg` is a current placeholder icon, not a locked brand mark.

## Evidence on Hand

- Product documentation and rules: `README.md`, `GLOSSARY.md`, `docs/trust-rating.md` (generated from `karmel/core/trust.py`), and `docs/adr/` (`0001`–`0003`).
- Desktop entry metadata: `data/io.github.basemnassar11.Karmel.desktop`.
- Existing GTK4/libadwaita UI implementation: `karmel/ui/` (`window.py`, `preview_dialog.py`, `cleanup_dialog.py`, `repair_dialog.py`, `reinstall_dialog.py`, `history_dialog.py`, `preferences_dialog.py`, and separated `*_text.py` modules).
- No marketing site, user testimonials, benchmarks, or press assets exist in the repository—do not fabricate any.

## Product Principles

1. **Preview before change**: Show the exact impact—removals, dependents, cleanup steps, and space freed—and re-verify before mutating the system.
2. **Safety over convenience**: Refuse **Protected Items**, keep **Leftover User Data** opt-in and Trash-backed, and isolate privileges to one-shot `pkexec` Operations.
3. **Transparent local trust**: Explain every **Trust Rating** through concrete, inspectable **Evidence** computed locally with zero telemetry.
4. **Unified inventory, honest Source boundaries**: Present all five **Sources** in one calm interface while respecting each Source's real constraints (such as snapd user data deletion or read-only `/usr/local`).
5. **Clear vocabulary and native fit**: Use `GLOSSARY.md` terms consistently and honor Ubuntu/GNOME desktop conventions, localization, and RTL layouts.

## Accessibility & Inclusion

- **Internationalization & RTL**: Every user-visible string must be wrapped in `gettext` (`karmel/i18n.py`, `_()`). Layouts must use `start`/`end` alignment and margins rather than `left`/`right` to support RTL languages (such as Arabic and Hebrew).
- **Desktop accessibility**: Conform to GNOME/GTK4 and libadwaita accessibility expectations (keyboard navigation, screen-reader labels, system theme/high-contrast respect).

# Karmel

A desktop app that lists all software installed on an Ubuntu machine, rates how trustworthy each item is, and removes items safely together with what they leave behind. See `GLOSSARY.md` for the vocabulary and `AGENTS.md` for the code layout.

Karmel is licensed GPL-3.0-or-later. It supports Ubuntu 24.04 and 26.04 (see `docs/adr/0002-minimum-release-24-04.md`).

**Status: early (0.3).** Karmel targets Ubuntu 24.04 and 26.04 and has over 1,100 automated tests, but it removes software as root, so try it on a non-critical machine first. Feedback and bug reports are welcome in [Issues](https://github.com/basemnassar11/karmel/issues); report security problems privately as `SECURITY.md` describes.

## Screenshots

![The list of installed software with a Trust Rating on every item, and the Details pane showing the Evidence for one item](docs/screenshots/list.png)

![The Removal Preview for Inkscape: the packages removed along with it, the space freed and the Remove button](docs/screenshots/removal-preview.png)

![The History: every Removal with its outcome, and Reinstall for the ones that can be reinstalled](docs/screenshots/history.png)

## Install

### From GitHub Releases (recommended)

Every application change publishes a new versioned `.deb` package on [GitHub Releases](https://github.com/basemnassar11/karmel/releases/latest).

1. Open the [latest release](https://github.com/basemnassar11/karmel/releases/latest) and download `karmel_<version>_all.deb` (and optionally `SHA256SUMS`).
2. *(Optional)* Verify the checksum:

```bash
sha256sum -c SHA256SUMS
```

3. Install the package with `apt` (this also installs all required Ubuntu dependencies):

```bash
sudo apt install ./karmel_<version>_all.deb
```

To upgrade later, download the newer `.deb` from GitHub Releases and run `sudo apt install ./karmel_<version>_all.deb` again. To uninstall, run `sudo apt remove karmel`.

If you use the GitHub CLI (`gh`), you can download and install the latest release directly:

```bash
gh release download --repo basemnassar11/karmel --pattern 'karmel_*_all.deb'
sudo apt install ./karmel_*_all.deb
```

### Build from source

Build the package locally (no root needed), inspect it, then install it:

```bash
sudo apt install debhelper dpkg-dev           # build tools, once
dpkg-buildpackage -us -uc -b                  # writes ../karmel_<version>_all.deb
dpkg-deb -I ../karmel_*_all.deb               # control data: version and Depends
dpkg-deb -c ../karmel_*_all.deb               # contents, modes and owners
sudo apt install ../karmel_*_all.deb          # apt also installs the dependencies
```

### What the package installs

The package puts these in place, all owned by root:

| Path | What |
|---|---|
| `/usr/bin/karmel` | the launcher (also `Karmel` in the application menu) |
| `/usr/lib/karmel/karmel/` | the Python package, imported by the launcher and by the helper |
| `/usr/libexec/karmel/karmel-helper` | the privileged helper, started by `pkexec` once per Operation |
| `/usr/share/polkit-1/actions/io.github.basemnassar11.Karmel.policy` | one polkit action per Operation kind, always `auth_admin`; each action's `exec.path` is the helper's path above |

It depends on `python3-apt`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-flatpak-1.0`, `pkexec` and `polkitd`; `snapd` is only recommended (without it the Snap Source is skipped). `docs/agents/packaging.md` says where the package's files come from and how to change them.

## Run

Installed: start **Karmel** from the menu, or run `karmel`. From a checkout, `python3 -m karmel` shows the window and lists everything, but a Removal needs the helper installed in a root-owned place, which you do yourself with `sudo scripts/dev-install-helper.sh` (it installs to the same paths as the .deb, so use one or the other). Every Operation asks an administrator for a password through polkit; nothing runs as root between Operations.

## Test

```
python3 -m pytest        # unit, helper (in test mode, no root), launcher and packaging tests
```

None of these change your system: the helper tests run unprivileged against a fixture root, and `tests/test_packaging.py` builds the .deb in a temporary directory and only inspects it. The .deb is never installed on your machine; installing it and making real Removals is the job of the VM tests below, including `scripts/vm-test.sh deb_install`.

## How the Trust Rating is computed

Every Installed Item gets one of four ratings, best first: **Trusted**, **Likely safe**, **Unverified**, **Risky**. Each rule in the table in `karmel/core/trust.py` says "when this holds, the item can be rated no higher than this level, because of this Evidence". Every rule that applies is shown to the user as Evidence, and the rating is the **lowest** level any applying rule allows, so a rule only ever caps a rating. An item no rule applies to is Unverified. Rules read only facts the Sources already provide (repository origin and signature, checksums of installed files, snap publisher and confinement, Flatpak remote and permissions, file ownership and modes); nothing is sent anywhere, and it is a heuristic, not a malware scan.

In short, per Source:

- **APT**: Trusted from Ubuntu's `main` or `restricted`, or with Ubuntu Pro (ESM) coverage; Likely safe from `universe` or `multiverse` without ESM, or from a signed third-party repository; Unverified from a PPA, an unsigned repository, or no configured repository at all.
- **Snap**: Trusted for a verified or starred publisher, strict confinement and the stable channel; Likely safe for other store snaps, classic confinement, non-stable channels or powerful interfaces; Unverified for devmode or a snap installed without a store signature.
- **Flatpak**: Trusted when Flathub verifies the publisher; Likely safe from Flathub unverified, from a GPG-verified other remote, with sandbox escapes, or at end of life; Unverified without GPG verification, without a remote, or from a bundle.
- **AppImage and Manual Install**: Unverified, because no package manager vouches for them; Risky if the file is world-writable, setuid or setgid.
- **Any Source**: files that no longer match their package's checksums make an item Risky (APT only today); a setuid program, root service or autostart entry caps it at Likely safe unless the Ubuntu archive ships it.

The complete table, one row per rule with its level and the Evidence text the user sees, is `docs/trust-rating.md`. It is generated from `RULES` (`python3 scripts/trust_doc.py`), and a test fails when it is out of date.

## Cleanup Steps per Source

A Removal can be followed by Cleanup Steps. Each has its own checkbox in the Preview, ticked by default; a step with nothing to clean is not shown, and a step that would take a Protected Item is skipped (the Removal and the other steps still run). Steps run in one Operation after the Removal has been verified, in this order, and a step that fails never undoes the Removal or stops later steps.

| Source | Cleanup Steps that run |
|---|---|
| APT | 1. **Unused Packages**: packages APT says nothing needs now, which were not caused by this Removal (those are Orphaned Dependencies and go with it). 2. **Leftover configuration**: configuration of packages that were already removed but not purged before this Removal started. 3. **Package cache**: the downloaded `.deb` files in `/var/cache/apt/archives`. |
| Snap | **Old versions of other snaps**: revisions snapd reports as disabled. The removed snap's own data in `~/snap/` is deleted by snapd, not by a step (`docs/adr/0003-snap-remove-deletes-user-data.md`). |
| Flatpak | **Unused runtimes**: runtimes and extensions that nothing uses any more, in the removed app's own (system or user) installation. |
| AppImage | **Launchers and icons**: the launcher, autostart entry and icons that belonged to it (an icon only if no remaining launcher names it). Launchers a package owns are never touched. |
| Manual Install | **Launchers and icons**, as for AppImage. `/usr/local` is never removed. |
| Every Source | **Left-behind Entries**: after the Removal, systemd links, autostart entries and file associations that no package owns and that point at something no longer there. Always offered, even when nothing is found yet. |

**Leftover User Data** (folders in your home) is not a Cleanup Step; it has its own checkboxes and nothing is deleted unless you tick it. **Clean up system** (header button) runs the same steps on their own, for every Source at once: APT's three steps, old snap revisions, unused Flatpak runtimes in both installations, and Left-behind Entries.

## Running the VM tests

Real Removals are tested only in disposable LXD virtual machines, never on your own machine. The unit tests never change the system; the VM scenarios make real `apt` removals through the real `pkexec` and helper, inside a throwaway VM.

**Prerequisite: the `lxd` snap.** Install and initialise it once:

```
sudo snap install lxd
sudo lxd init --auto
sudo usermod -aG lxd "$USER"   # then log out and in again
```

The machine needs hardware virtualisation (KVM), because the scenarios use `lxc launch --vm`, not containers. The VM downloads an Ubuntu cloud image and installs a few packages, so it needs network access.

**Run them with one command:**

```
scripts/vm-test.sh                       # every scenario, on Ubuntu 24.04
scripts/vm-test.sh --release 26.04       # on Ubuntu 26.04
scripts/vm-test.sh apt_removal_orphan    # one scenario
scripts/vm-test.sh --keep                # leave the VM for inspection (delete it yourself)
scripts/vm-test.sh --dry-run             # print the lxc commands, run nothing (works without LXD)
```

The script creates the VM, installs Karmel's helper and polkit policy in it (as `scripts/dev-install-helper.sh` does), runs each scenario, prints `PASS` or `FAIL` for each and destroys the VM. Without `lxc` it stops and says what to install.

`python3 -m pytest` runs the same scenarios as `tests/vm/test_scenarios.py` (one VM per scenario; set `KARMEL_VM_RELEASE=26.04` to change the release). They are skipped when `lxc` is not installed.

The `deb_install` scenario is the package's test: inside the VM it builds the .deb, installs it with apt (so the dependencies come from the archive), checks root ownership, that polkit's `exec.path` is the installed helper, that `karmel --smoke-test` shows the window under a virtual display, and that a real Removal works through the installed helper; then it purges the package and puts the dev install back for the other scenarios. Run it on both releases: `scripts/vm-test.sh deb_install` and `scripts/vm-test.sh --release 26.04 deb_install`.

**Adding a scenario:** add a bash script to `tests/vm/scenarios/` that `source`s `../lib.sh` and checks the system state afterwards (`assert_installed`, `assert_absent`, `fail`). It runs inside the VM as root; see `apt_removal_orphan.sh`. Scenarios share the VM, so use package names of your own and clean up after yourself.

## Contributing

Please open an issue before starting a large change, so we can agree on it first.

1. Run the app from a checkout with `python3 -m karmel` (dependencies come from Ubuntu packages, no virtualenv; see **Run** above).
2. Run the tests with `python3 -m pytest`; real Removals are tested only in the VM scenarios above.
3. Use the words in `GLOSSARY.md`; `AGENTS.md` describes the code layout and `docs/adr/` the decisions behind it.
4. Every application change ships as a new release; `docs/agents/packaging.md` says how.

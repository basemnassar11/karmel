# Karmel

A desktop app that lists all software installed on an Ubuntu machine, rates how trustworthy each item is, and removes items safely together with what they leave behind.

## Inventory

**Source**:
One way software gets onto the machine: APT, Snap, Flatpak, AppImage, or **Manual Install**.
_Avoid_: Backend (that is the code that reads a Source), package manager, origin

**Installed Item**:
One unit installed by exactly one **Source**: a deb package, a snap, a Flatpak app or runtime, an AppImage file, or a **Manual Install**. The same program from two Sources is two Installed Items.
_Avoid_: Package (only APT items are packages), app, program, entry

**AppStream Details**:
The human-readable name, summary and icon an installed Flatpak carries in its own AppStream metadata, shown as its **Installed Item**'s name, description and icon. The app ID remains the item's identity.
_Avoid_: appdata, metadata, label

**Manual Install**:
An **Installed Item** that no package manager owns: a directory in `/opt`, something in `/usr/local`, or a launcher file no package claims.
_Avoid_: Unpackaged software, custom install

**AppImage Folder**:
A folder Karmel looks in for AppImage Installed Items, including all its subfolders. Defaults live in the user's home; the user can add more.
_Avoid_: directory, library, scan path

**Application**:
An **Installed Item** shown in the default view: it has a visible launcher, is a Flatpak app or AppImage, or is a deb the user installed explicitly after the OS was installed.
_Avoid_: User-facing app, program

**System Component**:
Any **Installed Item** that is not an **Application**: libraries, runtimes, bases, and what came with the OS. Hidden unless "Show system packages" is on.
_Avoid_: System package, library

**Explicitly Installed**:
An **Installed Item** the user asked for, as opposed to one pulled in automatically as a dependency.
_Avoid_: Manual (clashes with **Manual Install**)

## Removal

**Operation**:
One confirmed, administrator-approved unit of work: a **Removal** with its **Cleanup Steps**, a standalone system cleanup, a **Reinstall**, or a **Repair**. One approval covers exactly one Operation. If the system changes between **Preview** and confirmation, the Operation is abandoned and previewed again.
_Avoid_: Job, transaction, task

**Repair**:
An **Operation** that finishes interrupted package changes and fixes broken dependencies, so later Operations can succeed.
_Avoid_: Fix, recover

**Reinstall**:
An **Operation** that puts a previously removed **Installed Item** back from the same **Source**, at whatever version that Source offers now.
_Avoid_: Restore, undo, rollback

**History**:
The machine-wide record of every **Operation**: what it removed, which **Cleanup Steps** ran, how much space each freed, and whether it finished.
_Avoid_: Log, audit trail

**Removal**:
Taking one or more **Installed Items** off the machine, together with their **Orphaned Dependencies**, in one of two **Removal Modes**.
_Avoid_: Uninstall, delete

**Removal Mode**:
Either "Remove", which keeps system configuration, or "Remove completely", which also removes system configuration and pre-ticks the item's **Leftover User Data**.
_Avoid_: Purge (the APT word, used only for APT)

**Preview**:
The simulated result of an **Operation**, shown before anything changes: what goes, what each **Cleanup Step** removes, what stops working, and the space freed. Nothing happens until the user confirms it.
_Avoid_: Dry run, plan, summary

**Removal Facts**:
The complete simulated result of a **Removal**: the items it takes, their **Orphaned Dependencies** and **Dependent Items**, the files and **Cleanup Step** candidates, and the reasons it would be refused. The **Preview** and the helper's execution list are both rendered from it. Never shown to the user.
_Avoid_: Plan, dry run, summary

**Orphaned Dependency**:
A package that becomes unneeded *because of* this **Removal**. Listed under "Removed along with it"; unticking one keeps it permanently.
_Avoid_: Autoremovable, unused dependency

**Unused Package**:
A package that was already unneeded before this **Operation** began. Removed only by its own **Cleanup Step**.
_Avoid_: Orphan (reserved for **Orphaned Dependency**)

**Dependent Item**:
An **Installed Item** that would be removed too because it needs the item being removed. Shown apart from **Orphaned Dependencies**, because the user loses something they use.
_Avoid_: Reverse dependency (the APT term; fine in code, not in the UI)

**Protected Item**:
An **Installed Item** that must never be removed because the machine needs it to boot, show a desktop, get online, or be administered. Any **Operation** whose **Preview** would remove one is refused, or that **Cleanup Step** is skipped.
_Avoid_: Essential (an APT field, one of several reasons for protection), critical package

**Desktop Metapackage**:
An APT package such as `ubuntu-desktop` that exists only to pull in a whole desktop. Removing one triggers a clear warning.

**Leftover User Data**:
Files in the current user's home folder that belong to a removed **Installed Item**, matched exactly by name. Never removed unless ticked in the **Preview**. For snaps, the user's data in `~/snap/` is always deleted by snapd itself, with a backup kept.
_Avoid_: Config, residue, user files

**Cleanup Step**:
One kind of tidying that follows a **Removal** or runs on its own, such as removing **Unused Packages**, leftover system configuration, the package cache, or old snap revisions. Each Cleanup Step has its own checkbox in the **Preview**.
_Avoid_: Housekeeping, purge

**Left-behind Entry**:
A service link, autostart entry or file association that no package owns and that points at something no longer on the machine. A deliberately masked service is not one.
_Avoid_: Leftover, junk, dangling file

## Trust

**Trust Rating**:
One of Trusted, Likely safe, Unverified, or Risky, given to every **Installed Item** from its provenance and integrity. It is a heuristic, not a malware scan.
_Avoid_: Score, safety, security level

**Evidence**:
The individual facts behind a **Trust Rating**, each one a rule that applied to the item and the highest level it allows. The rating is the lowest of these.
_Avoid_: Reasons, signals (a signal is raw data; Evidence is a rule that fired)

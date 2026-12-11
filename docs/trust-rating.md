# How the Trust Rating is computed

Generated from the rules table in `karmel/core/trust.py` by `python3 scripts/trust_doc.py`; do not edit by hand.

Every rule below that applies to an item is shown to the user as **Evidence**, and the item's rating is the **lowest** of the levels those rules allow. The column "Highest level" is the highest rating that rule permits, so a rule never raises a rating, it only caps it. An item no rule applies to is Unverified. Text in angle brackets, like `<file_facts.path>`, is a fact filled in for the item at hand. The rules read facts the Source backends already collected; nothing leaves the machine, and the rating is a heuristic about provenance and integrity, not a malware scan.

The shipped-privilege rows (setuid program, root service, autostart entry) appear twice: the Trusted row applies to items the Ubuntu archive ships, the Likely safe row to everything else.

Levels, best first: Trusted, Likely safe, Unverified, Risky.

| Highest level | Evidence shown when the rule applies |
|---|---|
| Trusted | From the Ubuntu archive (main or restricted), which Canonical maintains and supports with security updates. |
| Trusted | Covered by Ubuntu Pro (ESM) security updates. |
| Likely safe | From the Ubuntu archive (universe or multiverse) with no Ubuntu Pro (ESM) coverage, so it does not get guaranteed security updates. |
| Likely safe | From a signed third-party repository: the packages are authentic to that repository, but Ubuntu does not review them. |
| Unverified | From a PPA: personal package archives are uploaded by individuals and are not reviewed by Ubuntu. |
| Unverified | From a repository whose signature is not verified. |
| Unverified | This version is available from no configured repository (a local .deb, a removed repository, or a version no longer offered). |
| Trusted | Checking… |
| Risky | These installed files do not match the checksums of their package: <checksums.failed>. |
| Trusted | The installed files match the checksums of their package (configuration files are not checked). |
| Trusted | These files could not be read, so they were not checked: <checksums.unreadable>. |
| Trusted | From a verified or starred publisher, strictly confined, on the stable channel. |
| Likely safe | The publisher is not verified or starred by the Snap Store. |
| Likely safe | Uses classic confinement, so it is not sandboxed from your system. |
| Likely safe | Tracks a candidate, beta or edge channel, which is not the publisher's stable release. |
| Likely safe | Connected to the account-control interface, which can change user accounts. |
| Likely safe | Connected to the block-devices interface, which gives access to disks. |
| Likely safe | Connected to the docker-support interface, which allows container tooling that can reach most of the system. |
| Likely safe | Connected to the kernel-module-control interface, which can load code into the kernel. |
| Likely safe | Connected to the kubernetes-support interface, which allows container tooling that can reach most of the system. |
| Likely safe | Connected to the lxd-support interface, which allows full control of containers. |
| Likely safe | Connected to the network-control interface, which can reconfigure the network. |
| Likely safe | Connected to the personal-files interface, which gives access to chosen files in your home folder. |
| Likely safe | Connected to the snapd-control interface, which can install and remove other snaps. |
| Likely safe | Connected to the system-files interface, which gives access to chosen system files. |
| Unverified | Runs in devmode, so its sandbox is switched off. |
| Unverified | Installed locally without a store signature, so nothing vouches for it. |
| Unverified | Installed outside any package manager, at <file_facts.path> and owned by <file_facts.owner>, so nothing vouches for it. |
| Risky | <file_facts.path> can be changed by any user on this machine, so it could be swapped for something harmful. |
| Risky | <file_facts.path> is setuid, so it runs with its owner's privileges whoever starts it. |
| Risky | <file_facts.path> is setgid, so it runs with its group's privileges whoever starts it. |
| Trusted | This item ships a setuid or setgid program (<privileges.setuid_files>), which runs with more privilege than the person who starts it. |
| Likely safe | This item ships a setuid or setgid program (<privileges.setuid_files>), which runs with more privilege than the person who starts it. |
| Trusted | This item ships a system service that runs as root (<privileges.root_services>). |
| Likely safe | This item ships a system service that runs as root (<privileges.root_services>). |
| Trusted | This item ships an autostart entry (<privileges.autostart_entries>), so it starts when you log in. |
| Likely safe | This item ships an autostart entry (<privileges.autostart_entries>), so it starts when you log in. |
| Trusted | Verified on Flathub: Flathub has confirmed the publisher is the app's developer. |
| Likely safe | From Flathub, but the publisher is not verified there. |
| Likely safe | From Flathub, but verification status unknown offline. |
| Likely safe | From Flathub, which has no publisher verification for runtimes and extensions. |
| Likely safe | From another remote than Flathub whose packages are GPG-verified. |
| Unverified | From a remote that is set up without GPG verification. |
| Unverified | The remote it came from is no longer configured, so nothing vouches for it. |
| Unverified | Installed from a bundle file, not from a remote. |
| Likely safe | Can access your whole computer's files (host filesystem access). |
| Likely safe | Can access the system's own files (host-os filesystem access). |
| Likely safe | Can access everything in your home folder. |
| Likely safe | Can access all devices, including cameras, disks and input devices. |
| Likely safe | Can talk to the Flatpak portal, which lets it start programs outside its sandbox. |
| Likely safe | Has full access to the session bus, so it can talk to your other running programs. |
| Likely safe | Has full access to the system bus, so it can talk to system services. |
| Likely safe | It has reached end of life and no longer gets updates. |
| Likely safe | The runtime it runs on has reached end of life and no longer gets security updates. |

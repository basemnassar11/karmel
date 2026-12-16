# Flatpak AppStream details are display-only

An installed Flatpak's AppStream name, summary and icon are shown as the **Installed Item**'s name, description and icon, while its app ID stays its identity and the only value used for Protected Item checks, Leftover User Data matching, helper path validation and fingerprints. AppStream metadata is supplied by the app itself and two apps can share a name, so letting it drive those safety decisions could offer or protect the wrong data. The helper records the display name from its own fresh read of the installed ref, never from the plan.

## Considered Options

- **Replace the item's name with the AppStream name**: rejected, because the name is the identity key behind the Protected Item self-check, Leftover User Data matching, helper path validation, used-by subtraction and fingerprints; an app-controlled string must not drive them.
- **Fetch details or icons from the remote, or use libflatpak's locale-aware getters**: rejected, because Karmel is offline and the helper runs with `LC_ALL=C.UTF-8`; parsing the installed app's own untranslated AppStream XML is deterministic and reuses the data already loaded for the Flathub verified check.

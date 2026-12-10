# Plain "Remove" of a snap deletes its ~/snap data

Elsewhere, **Leftover User Data** is deleted only when the user ticks it. Snaps are the exception: `snap remove` always deletes `~/snap/<name>/`, and snapd offers no way to keep it. "Remove" therefore runs `snap remove`, which keeps an automatic backup snapshot (31 days by default) that **Reinstall** offers to restore. "Remove completely" runs `snap remove --purge`, which keeps no backup. The **Preview** names the path and says whether a backup is kept, so the deletion is never silent.

## Considered Options

- **Copy the data aside ourselves before removing**: rejected, because it re-implements snapd's snapshots and it would mean root reading the user's home folder.

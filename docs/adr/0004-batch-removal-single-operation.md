# Multi-item Removal across Sources runs as one fail-fast Operation

Removing multiple **Installed Items** at once—even across different **Sources**—runs as one **Operation** with one combined **Preview**, one `pkexec` password prompt ([ADR 0001](0001-one-shot-pkexec-helper.md)), and one **History** record holding per-item metadata so each reinstallable item can still be **Reinstalled** individually. Execution stops immediately on the first unexpected item failure (before remaining removals or **Cleanup Steps** run), while a user cancel stops cleanly between steps.

## Considered Options

- **One Operation per Source or item**: rejected, because `auth_admin` policy would prompt the user for a password multiple times for a single confirmed batch.
- **Best-effort continuation after an item failure**: rejected, because continuing into later removals and **Cleanup Steps** after an unexpected failure risks leaving the system in a harder-to-diagnose state; fail-fast keeps partial outcomes predictable.

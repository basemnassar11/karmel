# One-shot pkexec helper per Operation

All privileged work runs in a helper started by `pkexec` once per confirmed **Operation**, under polkit actions set to `auth_admin` (never `auth_admin_keep`). The helper reads the confirmed plan on stdin, validates it and simulates it again, does the work, reports progress as JSON lines, and exits. We chose this so that one password prompt covers exactly one Operation and nothing runs as root between Operations. Work in the user's home folder runs in a forked child that has fully dropped to the invoking user.

## Considered Options

- **D-Bus system service activated on demand**: cleaner progress and cancel channel, but it is a long-lived root process with a larger attack surface, and it is harder to guarantee one authorization per Operation.
- **PackageKit**: cannot purge, has its own polkit policy that keeps authorization for a while, and does not cover snap or Flatpak on Ubuntu.

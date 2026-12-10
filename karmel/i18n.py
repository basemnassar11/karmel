"""gettext setup. Wrap every user-visible string in _()."""

import gettext

# ponytail: system locale dirs only; point at a bundled locale dir when the .deb exists.
_ = gettext.translation("karmel", fallback=True).gettext

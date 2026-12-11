"""The test session speaks the C locale, so sizes and dates read the same on every machine."""

import os
import subprocess
import sys


def test_the_session_is_pinned_to_the_c_locale_and_so_are_the_subprocesses_it_starts():
    assert os.environ["LC_ALL"] == "C.UTF-8" and "LANGUAGE" not in os.environ

    child = subprocess.run([sys.executable, "-c", "import os; print(os.environ['LC_ALL'])"],
                           capture_output=True, text=True)

    assert child.stdout.strip() == "C.UTF-8"

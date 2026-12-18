"""Keep the owner Debian instance alive from a windowless Windows task."""

import os
from pathlib import Path
import re
import subprocess
import sys


def main() -> int:
    if os.name != "nt" or len(sys.argv) != 2 or not re.fullmatch(r"[A-Za-z0-9_-]+", sys.argv[1]):
        return 2
    wsl = Path(os.environ["SystemRoot"]) / "System32" / "wsl.exe"
    try:
        subprocess.run(
            [str(wsl), "--distribution", sys.argv[1], "--exec", "/bin/sleep", "infinity"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, check=False,
        )
    except OSError:
        return 2
    return 1  # The keeper should only exit if Debian or its launcher stopped.


if __name__ == "__main__":
    raise SystemExit(main())

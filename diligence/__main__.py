"""Module entrypoint for `python3 -m diligence`."""

import sys

from diligence.cli import main


if __name__ == "__main__":
    sys.exit(main())

"""Entry point of the packaged desktop apps (see diagnose-app.spec)."""

import sys

from diagnose.desktop import main

if __name__ == "__main__":
    sys.exit(main())

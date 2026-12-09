import sys

from wowstats.cli import main

# Guarded: the build's worker processes (wowstats.workers) are spawned and
# import this module again as __mp_main__.
if __name__ == "__main__":
    sys.exit(main())

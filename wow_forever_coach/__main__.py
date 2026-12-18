import sys

from wow_forever_coach.cli import main

# Guarded: the build's worker processes (wow_forever_coach.workers) are spawned and
# import this module again as __mp_main__.
if __name__ == "__main__":
    sys.exit(main())

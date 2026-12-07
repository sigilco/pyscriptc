import sys
from pathlib import Path


def run() -> int:
    print("name", Path(__file__).name)
    print("abs", Path(__file__).is_absolute())
    print("suffix", Path(__file__).suffix)
    anchor = Path(__file__).resolve().parent
    print("anchor-exists", anchor.exists())
    return 0


sys.exit(run())

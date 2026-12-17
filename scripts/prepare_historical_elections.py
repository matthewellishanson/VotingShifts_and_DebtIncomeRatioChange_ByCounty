"""Rebuild the offline KS/MO federal general election coverage and results."""
import sys
from pathlib import Path
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voting_debt.historical import prepare

if __name__ == "__main__":
    try:
        prepare(ROOT)
    except (ValueError, OSError, KeyError, BadZipFile) as exc:
        sys.exit(f"ERROR: {exc}")

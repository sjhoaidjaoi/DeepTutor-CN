"""Offline migration for pre-F1 campus homes. Requires a stopped deployment."""
import argparse
from pathlib import Path

from deeptutor.multi_user.session_revocation import migrate_offline


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--stopped-rotate-all-sessions", action="store_true", required=True)
    args = parser.parse_args()
    migrate_offline(args.data_dir.resolve() / "system/auth")

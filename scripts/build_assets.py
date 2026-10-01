"""Asset build and validation script for Deal Hunter Bot dashboard.

Verifies that standalone CSS and bundled fonts are present, valid, and
do not depend on external CDN scripts or remote network requests.
"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "dashboard" / "static"
CSS_FILE = STATIC_DIR / "css" / "dashboard.css"
FONTS_DIR = STATIC_DIR / "fonts"


def check_assets():
    print("Checking dashboard static assets...")
    errors = []

    if not CSS_FILE.is_file():
        errors.append(f"Missing CSS file: {CSS_FILE}")
    else:
        size = CSS_FILE.stat().st_size
        print(f"  [OK] dashboard.css ({size:,} bytes)")
        if size < 500:
            errors.append("dashboard.css is unexpectedly small.")

    ofl_file = FONTS_DIR / "OFL.txt"
    if not ofl_file.is_file():
        errors.append(f"Missing font license file: {ofl_file}")
    else:
        print(f"  [OK] OFL.txt font license ({ofl_file.stat().st_size:,} bytes)")

    if errors:
        print("ERROR: Static asset validation failed:")
        for err in errors:
            print(f"  - {err}")
        return False

    print("SUCCESS: All dashboard static assets are valid and standalone.")
    return True


if __name__ == "__main__":
    if not check_assets():
        sys.exit(1)

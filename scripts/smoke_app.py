"""Headless AppTest smoke test for the entrypoint and every page."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")

from streamlit.testing.v1 import AppTest  # noqa: E402


def run_page(path: Path, click_next: bool = False) -> int:
    app = AppTest.from_file(str(path), default_timeout=300)
    app.run()
    errors = [str(error) for error in app.exception]
    if click_next:
        buttons = [b for b in app.button if "next order" in str(b.label).lower()]
        if buttons:
            buttons[0].click().run()
            errors += [str(error) for error in app.exception]
    print(f"{path.relative_to(ROOT)}: exceptions={len(errors)}")
    for error in errors:
        print("   ", error[:600])
    return len(errors)


def main() -> None:
    targets = [ROOT / "streamlit_app.py"] + sorted((ROOT / "app_pages").glob("*.py"))
    total = sum(
        run_page(target, click_next=target.name == "02_live_board.py")
        for target in targets
    )
    print(f"TOTAL pages={len(targets)} exceptions={total}")
    if total:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

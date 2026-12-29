"""One canonical instruction block shared by all editorial roles."""
from pathlib import Path

QUALITY = (Path(__file__).resolve().parents[1] / "references/quality.md").read_text(encoding="utf8").strip()
PRIORITIES = ("P0", "P1", "P2", "P3")

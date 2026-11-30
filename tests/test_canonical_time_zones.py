"""S10 dry run: the Droplet's tzdata (2026f, no tzdata-legacy) has no backward-compatible aliases such as US/Eastern, so a
production module that names one raises ZoneInfoNotFoundError on the host (roster_coverage did, failing the gates and the
INITIAL forecast in the sandboxed morning replay). Production code (cbb_platform/prod, walkforward, game, v2) must name
canonical IANA zones only (America/New_York)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "cbb_platform"
LEGACY = re.compile(r"""["'](US/[A-Za-z_-]+|EST5EDT|EST|Eastern)["']""")


def test_production_code_names_only_canonical_zones():
    bad = []
    for sub in ("prod", "walkforward", "game", "v2"):
        for p in sorted((ROOT / sub).rglob("*.py")):
            for i, line in enumerate(p.read_text().splitlines(), 1):
                code = line.split("#", 1)[0]
                if LEGACY.search(code):
                    bad.append(f"{p.relative_to(ROOT.parent)}:{i}: {line.strip()}")
    assert not bad, "legacy time-zone aliases (absent on the Droplet):\n" + "\n".join(bad)

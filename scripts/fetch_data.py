"""Download the raw public data ClaimPilot is built on.

Run from the repo root:  python scripts/fetch_data.py

1. Synthea FHIR R4 sample bundles (~38 MB zip, synthetic patients; no real PHI).
   https://synthetichealth.github.io/synthea-sample-data/
2. Four CMS National Coverage Determinations from the Medicare Coverage Database API
   (public, no key; NCDs need no license agreement, unlike LCDs which embed AMA CPT codes).
   https://api.coverage.cms.gov/

Only standard library is used so this runs before any `pip install`.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

SYNTHEA_URL = (
    "https://synthetichealth.github.io/synthea-sample-data/downloads/latest/synthea_sample_data_fhir_latest.zip"
)
NCD_API = "https://api.coverage.cms.gov/v1/data/ncd?ncdid={id}&ncdver={ver}"
NCDS = {  # file stem -> (ncdid, version)   display ids: 240.4, 240.2, 100.1, 210.14
    "cpap": (226, 3),
    "oxygen": (169, 2),
    "bariatric": (57, 5),
    "ldct": (364, 2),
}


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        print(f"skip (exists) {dest.relative_to(ROOT)}")
        return
    print(f"GET {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "claimpilot-demo/0.1"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        dest.write_bytes(resp.read())


if __name__ == "__main__":
    for stem, (ncd_id, ver) in NCDS.items():
        download(NCD_API.format(id=ncd_id, ver=ver), RAW / "ncd" / f"{stem}.json")
    download(SYNTHEA_URL, RAW / "synthea" / "sample.zip")
    print(
        "done. next: python evals/build_cases.py --select && python scripts/prepare_data.py && python evals/build_cases.py"
    )

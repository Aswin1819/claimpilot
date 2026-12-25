"""Prepare ClaimPilot's data from the raw public downloads.

Run from the repo root:  python scripts/prepare_data.py

Inputs (downloaded by scripts/fetch_data.py, kept out of git because of size):
  data/raw/synthea/sample.zip   Synthea FHIR R4 sample bundles (synthetic patients, no real PHI)
  data/raw/ncd/*.json           CMS Medicare Coverage Database NCD documents (public API)

Outputs (small, committed to git so tests and CI run offline):
  data/patients/<patient_id>.json   slimmed FHIR bundles: only the clinical resource types
                                    ClaimPilot reads (see KEEP_TYPES)
  data/policies/<service>.json      the NCD fields ClaimPilot chunks (title, ids, HTML text)

Why slim the bundles? A full Synthea bundle is 2-4 MB, mostly billing resources (Claim,
ExplanationOfBenefit) and Provenance. Prior-auth review only needs the clinical record.
Patient demographics stay in the bundle on purpose: the PHI redaction layer is tested
against them, so they must be present locally.
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_ZIP = ROOT / "data" / "raw" / "synthea" / "sample.zip"
RAW_NCD = ROOT / "data" / "raw" / "ncd"
OUT_PATIENTS = ROOT / "data" / "patients"
OUT_POLICIES = ROOT / "data" / "policies"

KEEP_TYPES = {
    "Patient",
    "Condition",
    "Observation",
    "Procedure",
    "Device",
    "CarePlan",
    "MedicationRequest",
    "Encounter",
}

# service key -> (NCD file stem, CPT/HCPCS-style label shown in the UI)
POLICIES = {
    "cpap": ("cpap", "CPAP device for obstructive sleep apnea (E0601)"),
    "home_oxygen": ("oxygen", "Home oxygen therapy (E1390)"),
    "bariatric_surgery": ("bariatric", "Bariatric surgery, laparoscopic gastric bypass (43644)"),
    "ldct_lung_screening": ("ldct", "Lung cancer screening, low-dose CT (71271)"),
}

NCD_FIELDS = [
    "document_id",
    "document_version",
    "document_display_id",
    "title",
    "effective_date",
    "benefit_category",
    "item_service_description",
    "indications_limitations",
]


def slim_resource(r: dict) -> dict:
    """Drop bulky fields that carry no clinical meaning for prior auth."""
    r = dict(r)
    for k in ("text", "meta", "extension"):
        if r.get("resourceType") != "Patient":
            r.pop(k, None)
    if r["resourceType"] == "Encounter":
        # keep type/period/reason only
        r = {k: r[k] for k in ("resourceType", "id", "status", "class", "type", "period", "reasonCode") if k in r}
    return r


def prepare_patients(selected: set[str] | None) -> int:
    OUT_PATIENTS.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(RAW_ZIP) as z:
        for name in z.namelist():
            bundle = json.loads(z.read(name))
            entries = [e["resource"] for e in bundle.get("entry", [])]
            patients = [r for r in entries if r["resourceType"] == "Patient"]
            if not patients:
                continue  # hospital / practitioner information bundles
            pid = patients[0]["id"]
            if selected is not None and pid not in selected:
                continue
            kept = [slim_resource(r) for r in entries if r["resourceType"] in KEEP_TYPES]
            out = {
                "resourceType": "Bundle",
                "type": "collection",
                "entry": [{"fullUrl": f"urn:uuid:{r['id']}", "resource": r} for r in kept],
            }
            (OUT_PATIENTS / f"{pid}.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
            count += 1
    return count


def prepare_policies() -> None:
    OUT_POLICIES.mkdir(parents=True, exist_ok=True)
    for service, (stem, label) in POLICIES.items():
        doc = json.loads((RAW_NCD / f"{stem}.json").read_text(encoding="utf-8"))["data"][0]
        out = {k: doc.get(k) for k in NCD_FIELDS}
        out["service"] = service
        out["service_label"] = label
        out["source_url"] = (
            f"https://www.cms.gov/medicare-coverage-database/view/ncd.aspx?ncdid={doc['document_id']}"
            f"&ncdver={doc['document_version']}"
        )
        (OUT_POLICIES / f"{service}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    # Optional: a file of patient ids to keep (one per line). Default: every patient selected
    # by evals/build_cases.py, which writes evals/selected_patients.txt.
    sel_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evals" / "selected_patients.txt"
    selected = None
    if sel_file.exists():
        selected = {line.strip() for line in sel_file.read_text().splitlines() if line.strip()}
    prepare_policies()
    n = prepare_patients(selected)
    print(f"wrote {n} patient bundles to {OUT_PATIENTS} and {len(POLICIES)} policies to {OUT_POLICIES}")

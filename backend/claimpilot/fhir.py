"""Turn a FHIR R4 bundle into "facts": one short, citable line per clinical resource.

Why facts instead of raw FHIR?
  * The LLM reads short sentences far more reliably than nested JSON.
  * Every fact keeps the id of the FHIR resource it came from ("Observation/1234"),
    so every claim in a recommendation can be traced back to the exact source record.
  * Facts are the unit we retrieve, redact and cite. Nothing else about the patient
    leaves the system.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from .config import settings


@dataclass(frozen=True)
class Fact:
    ref: str  # FHIR reference, e.g. "Observation/0b1c..."  (the citation target)
    kind: str  # condition | observation | procedure | device | careplan | medication | encounter | demographics
    text: str  # human-readable, e.g. "Body mass index (BMI) [Ratio]: 35.76 kg/m2"
    when: date | None  # clinically relevant date (onset / effective / performed)
    value: float | None = None
    unit: str | None = None


@dataclass
class PatientRecord:
    patient_id: str
    patient: dict  # raw FHIR Patient (contains PHI; never sent to the LLM)
    facts: list[Fact] = field(default_factory=list)

    def age_on(self, on: date) -> int | None:
        bd = self.patient.get("birthDate")
        if not bd:
            return None
        b = date.fromisoformat(bd)
        return on.year - b.year - ((on.month, on.day) < (b.month, b.day))

    @property
    def display_name(self) -> str:
        """For the reviewer UI only (the reviewer is a covered entity and may see PHI)."""
        n = (self.patient.get("name") or [{}])[0]
        given = " ".join(n.get("given", []))
        return f"{given} {n.get('family', '')}".strip()


def _codeable_text(cc: dict | None) -> str:
    if not cc:
        return ""
    if cc.get("text"):
        return cc["text"]
    codings = cc.get("coding") or []
    return codings[0].get("display", "") if codings else ""


def _parse_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _observation_facts(r: dict) -> list[Fact]:
    ref = f"Observation/{r['id']}"
    name = _codeable_text(r.get("code"))
    when = _parse_date(r.get("effectiveDateTime"))
    out: list[Fact] = []
    if "valueQuantity" in r:
        q = r["valueQuantity"]
        v = q.get("value")
        unit = q.get("unit") or q.get("code") or ""
        out.append(
            Fact(
                ref,
                "observation",
                f"{name}: {round(v, 2) if isinstance(v, float) else v} {unit}".strip(),
                when,
                v,
                unit,
            )
        )
    elif "valueCodeableConcept" in r:
        out.append(Fact(ref, "observation", f"{name}: {_codeable_text(r['valueCodeableConcept'])}", when))
    elif "component" in r:  # e.g. blood pressure panel
        parts = []
        for c in r["component"]:
            q = c.get("valueQuantity") or {}
            if "value" in q:
                parts.append(f"{_codeable_text(c.get('code'))} {q['value']} {q.get('unit', '')}".strip())
        if parts:
            out.append(Fact(ref, "observation", f"{name}: " + "; ".join(parts), when))
    return out


def facts_from_bundle(bundle: dict) -> PatientRecord:
    resources = [e["resource"] for e in bundle.get("entry", [])]
    patient = next(r for r in resources if r["resourceType"] == "Patient")
    rec = PatientRecord(patient_id=patient["id"], patient=patient)
    for r in resources:
        t = r["resourceType"]
        if t == "Condition":
            status = _codeable_text(r.get("clinicalStatus")) or (r.get("clinicalStatus", {}).get("coding") or [{}])[
                0
            ].get("code", "")
            abated = r.get("abatementDateTime")
            txt = f"Diagnosis: {_codeable_text(r.get('code'))} (status: {status or 'unknown'}"
            txt += f", resolved {abated[:10]})" if abated else ")"
            rec.facts.append(Fact(f"Condition/{r['id']}", "condition", txt, _parse_date(r.get("onsetDateTime"))))
        elif t == "Observation":
            rec.facts.extend(_observation_facts(r))
        elif t == "Procedure":
            when = _parse_date((r.get("performedPeriod") or {}).get("start") or r.get("performedDateTime"))
            rec.facts.append(
                Fact(f"Procedure/{r['id']}", "procedure", f"Procedure performed: {_codeable_text(r.get('code'))}", when)
            )
        elif t == "Device":
            name = _codeable_text(r.get("type"))
            rec.facts.append(
                Fact(f"Device/{r['id']}", "device", f"Device: {name}", _parse_date(r.get("manufactureDate")))
            )
        elif t == "CarePlan":
            cats = [_codeable_text(c) for c in r.get("category", []) if _codeable_text(c)]
            acts = [_codeable_text(a.get("detail", {}).get("code")) for a in r.get("activity", [])]
            acts = [a for a in acts if a]
            if not (cats or acts):
                continue
            status = r.get("status", "")
            txt = f"Care plan ({status}): {', '.join(cats) or 'unspecified'}"
            if acts:
                txt += f"; activities: {', '.join(acts)}"
            rec.facts.append(
                Fact(f"CarePlan/{r['id']}", "careplan", txt, _parse_date((r.get("period") or {}).get("start")))
            )
        elif t == "MedicationRequest":
            med = _codeable_text(r.get("medicationCodeableConcept"))
            if med:
                rec.facts.append(
                    Fact(
                        f"MedicationRequest/{r['id']}",
                        "medication",
                        f"Medication ordered: {med} (status: {r.get('status', '')})",
                        _parse_date(r.get("authoredOn")),
                    )
                )
        elif t == "Encounter":
            typ = _codeable_text((r.get("type") or [{}])[0])
            reason = _codeable_text((r.get("reasonCode") or [{}])[0])
            cls = (r.get("class") or {}).get("code", "")
            txt = f"Encounter ({cls}): {typ}" + (f"; reason: {reason}" if reason else "")
            rec.facts.append(
                Fact(f"Encounter/{r['id']}", "encounter", txt, _parse_date((r.get("period") or {}).get("start")))
            )
    return rec


PATIENT_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


@lru_cache(maxsize=256)
def load_patient(patient_id: str) -> PatientRecord:
    """Load one patient bundle. Raises KeyError for an unknown, malformed or unreadable id."""
    if not PATIENT_ID_RE.match(patient_id):  # also blocks path traversal ("../x")
        raise KeyError(f"invalid patient id {patient_id!r}")
    path = Path(settings.data_dir) / "patients" / f"{patient_id}.json"
    if not path.is_file():
        raise KeyError(f"unknown patient {patient_id}")
    try:
        return facts_from_bundle(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, StopIteration) as e:  # bad JSON, or a bundle without a Patient
        raise KeyError(f"unreadable patient bundle {patient_id}") from e


def list_patients() -> list[dict]:
    out = []
    for p in sorted((Path(settings.data_dir) / "patients").glob("*.json")):
        rec = load_patient(p.stem)
        out.append(
            {
                "patient_id": rec.patient_id,
                "name": rec.display_name,
                "birth_date": rec.patient.get("birthDate"),
                "gender": rec.patient.get("gender"),
            }
        )
    return out

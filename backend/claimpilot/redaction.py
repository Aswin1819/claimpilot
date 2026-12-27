"""PHI redaction: the only door between patient data and the LLM.

Rules (modelled on the HIPAA Safe Harbor list of 18 identifiers, see LEARNING.md):
  1. Structured minimisation first: the Patient resource (name, address, phone, SSN, MRN,
     birth date) is never serialised. The LLM gets age (90+ collapsed) and sex only.
  2. Every FHIR resource id is swapped for a short alias (E1, E2, ...). Real ids stay in
     the server-side map, so citations can be resolved after the call.
  3. Absolute dates become offsets from the request date ("day -42"), which keeps the
     clinical timeline (recency matters for coverage) without revealing dates.
  4. Free text is scrubbed with patterns (SSN, phone, email, URLs, UUIDs, ZIP+4, dates) and
     with the patient's own known identifiers (names, street, city, postal code, record ids).
  5. A final guard (`assert_no_phi`) scans the patient-derived part of the exact outgoing
     string (the PATIENT FACTS block) for any known identifier or identifier pattern and
     refuses to send if one slipped through. Fail closed, never fail open. The engine runs it
     before every judge call, and the judges run it again on what they actually send.

Identifier terms come in two kinds. Strong terms (record ids, phone, postal code, street,
birth date, and names as Synthea writes them, e.g. "Agustin437") are matched case-insensitively.
Name words (a name without its digits, e.g. "Li", and the city) are matched case-sensitively as
whole words, so a city called "Reading" does not erase "blood pressure reading".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .fhir import Fact, PatientRecord

SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
URL_RE = re.compile(r"https?://\S+")
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
ZIP4_RE = re.compile(r"\b\d{5}-\d{4}\b")
ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?:T[\d:.+\-Z]+)?\b")
US_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


class PHILeakError(RuntimeError):
    """Raised when an outgoing LLM payload still contains a known identifier."""


@dataclass
class RedactionContext:
    """Per-request state: alias map and the identifiers to scrub for this patient."""

    request_date: date
    alias_to_ref: dict[str, str] = field(default_factory=dict)
    ref_to_alias: dict[str, str] = field(default_factory=dict)
    sensitive_terms: list[str] = field(default_factory=list)  # strong terms: ids, full names, street, birth date
    name_words: list[str] = field(default_factory=list)  # names without digits, city (case-sensitive)

    @classmethod
    def for_patient(cls, rec: PatientRecord, request_date: date) -> RedactionContext:
        p = rec.patient
        terms: set[str] = {rec.patient_id}
        words: set[str] = set()
        for n in p.get("name", []):
            for part in n.get("given", []) + [n.get("family", "")]:
                # Synthea appends digits to names ("Agustin437"); scrub both forms. Short names
                # such as "Li" or "Wu" count too: length is no reason to let a name through.
                if not part:
                    continue
                terms.add(part)
                stripped = re.sub(r"\d+$", "", part)
                if len(stripped) >= 2 and stripped != part:
                    words.add(stripped)
        for a in p.get("address", []):
            terms.update(x for x in a.get("line", []) if x)
            if a.get("postalCode"):
                terms.add(a["postalCode"])
            if a.get("city"):
                words.add(a["city"])
        for t in p.get("telecom", []):
            if t.get("value"):
                terms.add(t["value"])
        for ident in p.get("identifier", []):
            if ident.get("value"):
                terms.add(ident["value"])
        if p.get("birthDate"):
            terms.add(p["birthDate"])
        # longest first so "Agustin437" is replaced before "Agustin"
        return cls(
            request_date=request_date,
            sensitive_terms=sorted(terms, key=len, reverse=True),
            name_words=sorted(words - terms, key=len, reverse=True),
        )

    # -- aliases -----------------------------------------------------------
    def alias(self, ref: str) -> str:
        """Stable short id (E1, E2, ...) for a FHIR reference; the real id never leaves the server."""
        if ref not in self.ref_to_alias:
            a = f"E{len(self.alias_to_ref) + 1}"
            self.ref_to_alias[ref], self.alias_to_ref[a] = a, ref
        return self.ref_to_alias[ref]

    def resolve(self, alias: str) -> str | None:
        return self.alias_to_ref.get(alias)

    # -- text scrubbing ----------------------------------------------------
    def relative_day(self, d: date) -> str:
        delta = (d - self.request_date).days
        return "request day" if delta == 0 else f"day {delta:+d}"

    def _term_patterns(self) -> list[re.Pattern[str]]:
        strong = [re.compile(rf"(?<!\w){re.escape(t)}(?!\w)", re.I) for t in self.sensitive_terms]
        weak = [re.compile(rf"(?<!\w){re.escape(t)}(?!\w)") for t in self.name_words]
        return strong + weak

    def scrub(self, text: str) -> str:
        for pattern in self._term_patterns():
            text = pattern.sub("[REDACTED]", text)
        text = SSN_RE.sub("[SSN]", text)
        text = EMAIL_RE.sub("[EMAIL]", text)
        text = URL_RE.sub("[URL]", text)
        text = UUID_RE.sub("[ID]", text)
        text = ZIP4_RE.sub("[ZIP]", text)
        text = PHONE_RE.sub("[PHONE]", text)

        def _iso(m: re.Match) -> str:
            try:
                return f"[{self.relative_day(date(int(m[1]), int(m[2]), int(m[3])))}]"
            except ValueError:
                return "[DATE]"

        def _us(m: re.Match) -> str:
            try:
                return f"[{self.relative_day(date(int(m[3]), int(m[1]), int(m[2])))}]"
            except ValueError:
                return "[DATE]"

        text = ISO_DATE_RE.sub(_iso, text)
        return US_DATE_RE.sub(_us, text)

    def scrub_identifiers(self, text: str) -> str:
        """The scrubber for text people write about a patient (decision reasons, intake notes).

        Same identifier rules as scrub(), minus the date rewrite: a clinical date in a reason
        ("sleep study on 2026-11-01") is part of the medical record and of the letter the patient
        gets, so it stays. The patient's birth date is still removed (it is a known identifier).
        """
        for pattern in self._term_patterns():
            text = pattern.sub("[patient identifier removed]", text)
        for pattern, label in (
            (SSN_RE, "[SSN removed]"),
            (EMAIL_RE, "[email removed]"),
            (URL_RE, "[link removed]"),
            (UUID_RE, "[record id removed]"),
            (ZIP4_RE, "[ZIP removed]"),
            (PHONE_RE, "[phone removed]"),
        ):
            text = pattern.sub(label, text)
        return text

    def fact_line(self, fact: Fact) -> dict:
        """What the LLM sees for one fact: alias id, scrubbed text, relative day."""
        when = self.relative_day(fact.when) if fact.when else "date unknown"
        return {"id": self.alias(fact.ref), "text": self.scrub(fact.text), "when": when}

    # -- the final guard ---------------------------------------------------
    def assert_no_phi(self, payload: str) -> None:
        """Refuse to send if the patient-derived part of `payload` still holds an identifier.

        In a judge prompt the patient-derived part is the PATIENT FACTS block; the rest is fixed
        text (system prompt, criterion, policy clauses) that never contains patient data, and
        scanning it would block reviews whenever a name is also an ordinary word. A payload with
        no PATIENT FACTS block is scanned whole.
        """
        section = payload
        start = payload.find("PATIENT FACTS:")
        if start != -1:
            end = payload.find("\n\nReturn the verdict", start)
            section = payload[start : end if end != -1 else None]
        for pattern in self._term_patterns():
            if pattern.search(section):
                raise PHILeakError("outgoing LLM payload contains a patient identifier; refusing to send")
        for pattern, label in (
            (SSN_RE, "SSN"),
            (UUID_RE, "UUID"),
            (EMAIL_RE, "email"),
            (PHONE_RE, "phone"),
            (ZIP4_RE, "ZIP+4"),
            (ISO_DATE_RE, "date"),
            (US_DATE_RE, "date"),
        ):
            if pattern.search(section):
                raise PHILeakError(f"outgoing LLM payload matches the {label} pattern; refusing to send")


def safe_harbor_age(age: int | None) -> str:
    """Safe Harbor: ages over 89 must be aggregated into a single 90+ category."""
    if age is None:
        return "unknown"
    return "90 or older" if age >= 90 else str(age)


def demographics_line(rec: PatientRecord, ctx: RedactionContext) -> dict:
    age = rec.age_on(ctx.request_date)
    sex = rec.patient.get("gender", "unknown")
    return {
        "id": ctx.alias(f"Patient/{rec.patient_id}"),
        "text": f"Patient age {safe_harbor_age(age)} years on the request date; sex {sex}",
        "when": "request day",
    }

"""Structure-aware chunking of CMS National Coverage Determinations (NCDs).

A naive chunker splits text every N tokens, so one criterion ends up split across chunks and
two criteria share one. Citations then point at "somewhere around here". Instead we follow
the document's own structure:

    section (A. General / B. Nationally Covered Indications / C. Non-Covered / D. Other)
      -> paragraph            id like  B.p2
      -> numbered list item   id like  B.5
         -> nested sub-item   id like  B.5.a

Each clause becomes one chunk with a stable, human-readable id ("NCD 240.4 §B.5.a").
The chunk text used for search is prefixed with its headings and parent item, so a
sub-item like "AHI >= 15 events per hour" still matches a query about CPAP coverage.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from .config import settings

SECTION_RE = re.compile(r"^([A-Z])\.\s+(.*)$")


@dataclass(frozen=True)
class Clause:
    clause_id: str  # e.g. "240.4:B.5.a" (unique across all policies)
    policy_id: str  # NCD display id, e.g. "240.4"
    service: str  # our service key, e.g. "cpap"
    section: str  # "B. Nationally Covered Indications"
    path: str  # "B.5.a"
    text: str  # the clause itself, shown to reviewers
    context: str  # headings + parent item text, used for retrieval only

    @property
    def label(self) -> str:
        return f"NCD {self.policy_id} §{self.path}"

    @property
    def search_text(self) -> str:
        return f"{self.context} :: {self.text}"


def _clean(s: str) -> str:
    s = s.replace("\xa0", " ").replace("\ufffd", "'")
    return re.sub(r"\s+", " ", s).strip()


class _NCDParser(HTMLParser):
    """Walks NCD HTML and emits (path, text, context) for every paragraph and list item."""

    def __init__(self, default_section: str):
        super().__init__(convert_charrefs=True)
        self.section_letter = default_section
        self.section_title = default_section
        self.subheading = ""
        self.para_n = 0
        self.section_lists = 0  # how many top-level lists this section has had
        self.last_anchor = default_section  # id of the paragraph a later list hangs under
        self.lists: list[dict] = []  # stack: {"type": "1"|"a"|"ul", "n": int, "item_text": str}
        self.buf: list[str] = []
        self.in_strong = False
        self.strong_only = True
        self.out: list[tuple[str, str, str]] = []

    # -- helpers -----------------------------------------------------------
    def _path_prefix(self) -> str:
        parts = [self.lists[0]["anchor"]]
        for lst in self.lists:
            n = lst["n"]
            parts.append(chr(96 + n) if lst["type"] == "a" else str(n))
        return ".".join(parts)

    def _context(self) -> str:
        ctx = [self.section_title]
        if self.subheading:
            ctx.append(self.subheading)
        ctx.extend(lst["item_text"] for lst in self.lists[:-1] if lst["item_text"])
        return " > ".join(c for c in ctx if c)

    def _flush(self, kind: str) -> None:
        text = _clean("".join(self.buf))
        self.buf = []
        if not text:
            return
        if kind == "p":
            m = SECTION_RE.match(text)
            if m and self.strong_only:
                if m.group(1) != self.section_letter:
                    self.para_n, self.section_lists = 0, 0
                self.section_letter, self.section_title = m.group(1), text
                self.subheading, self.last_anchor = "", m.group(1)
                return
            # short line without sentence punctuation = a heading ("Group I:", "Beneficiary Eligibility Criteria")
            if len(text) < 60 and not text.endswith((".", ";", ",")):
                self.subheading = text
                return
            self.para_n += 1
            pid = f"{self.section_letter}.p{self.para_n}"
            self.out.append((pid, text, self._context()))
            self.last_anchor = pid
            if text.endswith(":"):
                self.subheading = text[:200]
        else:  # list item
            self.lists[-1]["item_text"] = text[:300]
            self.out.append((self._path_prefix(), text, self._context()))

    # -- HTMLParser callbacks -----------------------------------------------
    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self.buf, self.strong_only = [], True
        elif tag == "strong":
            self.in_strong = True
        elif tag in ("ol", "ul"):
            if self.lists and self.buf:  # list nested inside an <li>: flush the item's lead-in
                self._flush("li")
            elif not self.lists and self.buf:
                self._flush("p")
            typ = "ul" if tag == "ul" else (dict(attrs).get("type") or "1")
            anchor = ""
            if (
                not self.lists
            ):  # first list in a section uses the section letter (B.5.a), later ones their paragraph (B.p6.1)
                anchor = self.section_letter if self.section_lists == 0 else self.last_anchor
                self.section_lists += 1
            self.lists.append({"type": typ, "n": 0, "item_text": "", "anchor": anchor})
        elif tag == "li" and self.lists:
            self.lists[-1]["n"] += 1
            self.lists[-1]["item_text"] = ""
            self.buf = []
        elif tag == "br" and self.buf:
            self.buf.append(" ")

    def handle_endtag(self, tag):
        if tag == "p" and not self.lists:
            self._flush("p")
        elif tag == "strong":
            self.in_strong = False
        elif tag == "li" and self.lists:
            self._flush("li")
        elif tag in ("ol", "ul") and self.lists:
            if self.buf:
                self._flush("li")
            self.lists.pop()
            if not self.lists:
                self.subheading = ""  # a heading like "Group I:" ends with its list

    def handle_data(self, data):
        if data.strip() and not self.in_strong:
            self.strong_only = False
        self.buf.append(data)


def chunk_policy(doc: dict) -> list[Clause]:
    policy_id = doc["document_display_id"]
    clauses: list[Clause] = []
    for field_name, default_section in (("item_service_description", "A"), ("indications_limitations", "B")):
        raw = html.unescape(html.unescape(doc.get(field_name) or ""))  # API double-escapes HTML
        p = _NCDParser(default_section)
        p.feed(raw)
        p.close()
        if p.buf:
            p._flush("p")
        seen: dict[str, int] = {}
        for path, text, ctx in p.out:
            # the rare duplicate path (malformed HTML) gets a suffix so ids stay unique
            seen[path] = seen.get(path, 0) + 1
            if seen[path] > 1:
                path = f"{path}~{seen[path]}"
            clauses.append(
                Clause(
                    clause_id=f"{policy_id}:{path}",
                    policy_id=policy_id,
                    service=doc["service"],
                    section=ctx.split(" > ")[0],
                    path=path,
                    text=text,
                    context=f"{doc['title']} > {ctx}",
                )
            )
    return clauses


@lru_cache(maxsize=1)
def load_policies() -> dict[str, dict]:
    """service key -> policy document (with its clauses)."""
    out = {}
    for f in sorted((Path(settings.data_dir) / "policies").glob("*.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["clauses"] = chunk_policy(doc)
        out[doc["service"]] = doc
    return out


def policy_version(service: str) -> dict:
    """Which edition of a policy a review used: the payer's own version number and effective date,
    plus a hash of the clause text. The hash catches an edit even when the version number was not
    bumped, which happens with real payer policies."""
    import hashlib

    doc = load_policies()[service]
    sha = hashlib.sha256("\n".join(f"{c.clause_id}\t{c.text}" for c in doc["clauses"]).encode()).hexdigest()
    return {
        "version": str(doc.get("document_version", "")),
        "effective_date": doc.get("effective_date", ""),
        "content_sha256": sha[:16],
    }


def reload_policies() -> None:
    """Forget the cached policies and the policy search index, so the next review reads the
    files again (used when a payer publishes a new policy version)."""
    from . import engine

    load_policies.cache_clear()
    engine.policy_index.cache_clear()


def all_clauses() -> list[Clause]:
    return [c for doc in load_policies().values() for c in doc["clauses"]]


def clause_by_id(clause_id: str) -> Clause | None:
    return next((c for c in all_clauses() if c.clause_id == clause_id), None)

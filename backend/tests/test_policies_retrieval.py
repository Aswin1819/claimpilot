"""Structure-aware chunking and hybrid retrieval."""

import numpy as np

from claimpilot.engine import policy_index
from claimpilot.policies import all_clauses, clause_by_id, load_policies
from claimpilot.retrieval import BM25, HashEmbedder, HybridIndex, rrf, tokenize


def test_all_four_ncds_loaded_with_real_ids():
    pol = load_policies()
    assert {d["document_display_id"] for d in pol.values()} == {"240.4", "240.2", "100.1", "210.14"}


def test_clause_ids_are_unique():
    ids = [c.clause_id for c in all_clauses()]
    assert len(ids) == len(set(ids))


def test_nested_list_items_get_their_own_clause_with_parent_context():
    c = clause_by_id("240.4:B.5.a")
    assert "15 events per hour" in c.text
    assert "AHI or RDI" in c.context  # parent item text travels with the sub-item
    assert c.label == "NCD 240.4 §B.5.a"


def test_second_list_in_a_section_is_anchored_to_its_paragraph():
    # LDCT: eligibility list is B.1-B.5; the counseling list hangs under paragraph B.p3
    assert "Age 50 - 77" in clause_by_id("210.14:B.1").text
    assert "Shared decision-making" in clause_by_id("210.14:B.p3.2").text


def test_section_headings_are_not_clauses():
    assert not any(c.text.startswith("B. Nationally Covered") for c in all_clauses())


def test_bm25_prefers_exact_terms():
    bm = BM25(["oxygen saturation at or below 88%", "body mass index of 35", "apnea hypopnea index AHI"])
    s = bm.scores("AHI apnea")
    assert int(np.argmax(s)) == 2


def test_rrf_rewards_agreement():
    fused = rrf([[1, 2, 3], [1, 3, 2]])
    assert max(fused, key=fused.get) == 1


def test_hash_embedder_is_normalised_and_deterministic():
    e = HashEmbedder()
    a, b = e.embed(["sleep apnea", "sleep apnea"])
    assert np.isclose(np.linalg.norm(a), 1.0) and np.allclose(a, b)


def test_hybrid_search_respects_service_mask():
    hits = policy_index().search("cpap", "body mass index 35", k=3)
    assert all(c.service == "cpap" for c, _ in hits)


def test_policy_retrieval_finds_the_threshold_clauses():
    top = [
        c.clause_id
        for c, _ in policy_index().search("cpap", "AHI or RDI greater than or equal to 15 events per hour", k=3)
    ]
    assert any(t.startswith("240.4:B.5") for t in top)
    top = [
        c.clause_id
        for c, _ in policy_index().search("home_oxygen", "arterial PO2 at or below 55 mm Hg oxygen saturation 88", k=3)
    ]
    assert "240.2:B.1" in top


def test_tokenizer_keeps_decimals():
    assert "35.76" in tokenize("BMI 35.76 kg/m2")


def test_empty_index_is_safe():
    assert HybridIndex([], HashEmbedder()).search("x") == []

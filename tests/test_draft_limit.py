"""Draft limit counts new pending items, not already-drafted ones at the top of the list."""
import json
from es import draft, common


def test_draft_limit_skips_already_pending_and_drafts_later_candidates(tmp_path, monkeypatch):
    root = tmp_path
    (root / "data" / "candidates").mkdir(parents=True)
    (root / "review" / "pending").mkdir(parents=True)
    (root / "review" / "approved").mkdir(parents=True)
    (root / "review" / "rejected").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "config" / "niche.yaml").write_text("window_s: [30, 55]\n")
    monkeypatch.setattr(draft, "ROOT", root)
    monkeypatch.setattr(common, "ROOT", root)
    cands = []
    for i, vid in enumerate(["old1", "old2", "new1", "new2", "new3"]):
        cands.append({"id": vid, "title": "मेरी कहानी संघर्ष", "rights": {"ok": True}, "tier": "B"})
        if vid.startswith("old"):
            (root / "review" / "pending" / f"{vid}.json").write_text(json.dumps({"id": vid, "status": "pending_review"}))
    (root / "data" / "candidates" / "2026-12-31.json").write_text(json.dumps({"candidates": cands}))

    def fake_item(c, tr, niche):
        return {"id": c["id"], "status": "pending_review"}, None
    monkeypatch.setattr(draft, "draft_item", fake_item)
    monkeypatch.setattr(draft, "load_yaml", lambda name: {"window_s": [30, 55]})
    made = draft.run("2026-12-31", transcribe=False, limit=2)
    assert made == 2
    assert (root / "review" / "pending" / "new1.json").exists()
    assert (root / "review" / "pending" / "new2.json").exists()
    assert not (root / "review" / "pending" / "new3.json").exists()

from pathlib import Path
import pytest

from es import minors


def test_model_file_present_on_box_or_skip():
    if not minors.model_available():
        pytest.skip("age model is local and gitignored")
    assert minors.AGE_MODEL.name == "age_googlenet.onnx"


def test_insert_with_child_is_rejected():
    if not minors.model_available():
        pytest.skip("age model is local and gitignored")
    child = Path("projects/FtvdmkQ-GsM/images/img4.jpg")
    adult = Path("projects/FtvdmkQ-GsM/images/img1.jpg")
    if not child.exists() or not adult.exists():
        pytest.skip("review inserts not present")
    assert minors.check_image(child)["ok"] is False
    assert minors.check_image(adult)["ok"] is True


def test_staging_calls_visual_minors_gate():
    text = Path("ready_to_upload/produce.py").read_text() if Path("ready_to_upload/produce.py").exists() else ""
    if not text:
        pytest.skip("produce.py is local")
    assert "visual minors" in text or "es_minors.check_inserts" in text
    assert "minor_insert_tries" in text

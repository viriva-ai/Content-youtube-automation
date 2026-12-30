"""Regression test: dub lines may sit up to the draft pad (0.5 s) outside the window segment."""
import pytest
from es.render import _load, _map
import json


def _offs(segs):
    offs, t = [], 0.0
    for sg in segs:
        offs.append((sg[0], sg[1], t)); t += sg[1] - sg[0]
    return offs


def test_line_starting_half_second_before_segment_is_clamped():
    offs = _offs([[4.0, 57.31, 436, 0, 1170]])
    assert _map(offs, 3.5) == 0.0          # oma5aRQWyu8 crash: "line time 3.5 is outside every segment"
    assert _map(offs, 57.6) == pytest.approx(53.31)
    assert _map(offs, 7.0) == pytest.approx(3.0)


def test_line_far_outside_every_segment_still_raises():
    offs = _offs([[4.0, 20.0, None, None, None], [30.0, 50.0, None, None, None]])
    with pytest.raises(ValueError):
        _map(offs, 2.0)
    with pytest.raises(ValueError):
        _map(offs, 25.0)
    with pytest.raises(ValueError):
        _map(offs, 52.0)
    # gap edges within the pad clamp to the nearer segment edge
    assert _map(offs, 20.4) == pytest.approx(16.0)
    assert _map(offs, 29.6) == pytest.approx(16.0)

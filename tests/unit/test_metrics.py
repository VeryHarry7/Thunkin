import pytest

from thunkin.eval.metrics import shot_boundary_f1


def test_perfect_and_empty():
    assert shot_boundary_f1([48], [48]) == 1.0
    assert shot_boundary_f1([], []) == 1.0
    assert shot_boundary_f1([5], []) == 0.0
    assert shot_boundary_f1([], [5]) == 0.0


def test_tolerance_is_plus_minus_one():
    assert shot_boundary_f1([49], [48]) == 1.0
    assert shot_boundary_f1([47], [48]) == 1.0
    assert shot_boundary_f1([50], [48]) == 0.0
    assert shot_boundary_f1([50], [48], tolerance=2) == 1.0


def test_known_f1_value():
    # expected {10, 50, 90}; detected {10, 51, 70}: TP=2, FP=1, FN=1 -> P=R=2/3 -> F1=2/3
    assert shot_boundary_f1([10, 51, 70], [10, 50, 90]) == pytest.approx(2 / 3)
    # one spurious extra cut: P=1/2, R=1 -> F1=2/3
    assert shot_boundary_f1([10, 30], [10]) == pytest.approx(2 / 3)


def test_one_to_one_matching():
    # two detections near one expected cut count once
    assert shot_boundary_f1([10, 11], [10]) == pytest.approx(2 / 3)

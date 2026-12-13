"""Evaluation metrics (see docs/EVALUATION.md section 3). WP-12 owns this module."""

from collections.abc import Iterable


def shot_boundary_f1(
    detected: Iterable[int], expected: Iterable[int], *, tolerance: int = 1
) -> float:
    """F1 of detected vs ground-truth cut frames, matched one-to-one within `tolerance` frames.

    A cut is the index of the first frame of the new shot. Detected cut `d` matches expected cut
    `e` if `|d - e| <= tolerance`; each cut matches at most once (greedy in sorted order, which is
    optimal for points on a line). With TP matched pairs, FP = |detected| - TP and
    FN = |expected| - TP:

        precision = TP / (TP + FP),  recall = TP / (TP + FN),  F1 = 2PR / (P + R)

    Equivalent to F1 = 2 TP / (|detected| + |expected|). If both sets are empty the result is 1.0
    (a single-shot clip with no cuts detected is perfect); if exactly one is empty it is 0.0.
    """
    det = sorted(set(int(x) for x in detected))
    exp = sorted(set(int(x) for x in expected))
    if not det and not exp:
        return 1.0
    i = j = tp = 0
    while i < len(det) and j < len(exp):
        if abs(det[i] - exp[j]) <= tolerance:
            tp += 1
            i += 1
            j += 1
        elif det[i] < exp[j]:
            i += 1
        else:
            j += 1
    return 2.0 * tp / (len(det) + len(exp))

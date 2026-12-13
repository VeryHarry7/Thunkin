"""Evaluation harness (docs/EVALUATION.md). Pure numpy/OpenCV; no torch."""

from thunkin.eval.runner import Report, Result, assert_targets, evaluate, evaluate_fixtures
from thunkin.eval.targets import Target, load_targets

__all__ = [
    "Report",
    "Result",
    "Target",
    "assert_targets",
    "evaluate",
    "evaluate_fixtures",
    "load_targets",
]

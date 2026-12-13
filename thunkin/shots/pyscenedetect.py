"""PySceneDetect backend (optional dependency): wraps its ContentDetector.

Install with `pip install "thunkin[shots]"`. The constructor raises `BackendUnavailable` if the
package is missing.
"""

import numpy as np

from thunkin import registry
from thunkin.errors import BackendUnavailable
from thunkin.shots.common import enforce_min_shot_frames, spans_from_cuts
from thunkin.types import FrameSource, ShotSpan


@registry.register("shots", "pyscenedetect")
class PySceneDetectShotDetector:
    name = "pyscenedetect"

    def __init__(self, *, threshold: float = 27.0, fps: float = 24.0) -> None:
        try:
            import scenedetect
            from scenedetect.detectors import ContentDetector
        except ImportError as exc:
            raise BackendUnavailable(
                "the 'pyscenedetect' shots backend needs PySceneDetect: "
                'pip install "thunkin[shots]"'
            ) from exc
        self._scenedetect = scenedetect
        self._detector_cls = ContentDetector
        self.threshold = threshold
        self.fps = fps
        self.warnings: list[str] = []

    def params(self) -> dict:
        return {
            "threshold": self.threshold,
            "scenedetect_version": self._scenedetect.__version__,
        }

    def detect(self, frames: FrameSource, *, min_shot_frames: int = 12) -> list[ShotSpan]:
        rng = frames.frame_range()
        tc = self._scenedetect.FrameTimecode
        det = self._detector_cls(threshold=self.threshold, min_scene_len=min_shot_frames)
        cuts: list[int] = []
        for k, frame in frames.iter():
            rel = k - rng.start_frame
            bgr = np.ascontiguousarray(frame[:, :, ::-1])
            cuts += [c.frame_num for c in det.process_frame(tc(rel, self.fps), bgr)]
        cuts += [c.frame_num for c in det.post_process(tc(len(frames) - 1, self.fps))]
        scored = {rng.start_frame + c: 1.0 for c in cuts}
        kept = enforce_min_shot_frames(scored, rng.start_frame, rng.end_frame, min_shot_frames)
        return spans_from_cuts(frames, kept)

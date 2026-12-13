"""The only module that shells out. Uses a system ffmpeg if present, else the imageio-ffmpeg one."""

import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from thunkin.errors import BackendUnavailable, UserInputError

PROVENANCE_COMMENT = "edited with thunkin"


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    """Path to an ffmpeg binary, preferring the system one."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001 - any failure means no usable binary
        raise BackendUnavailable(
            "ffmpeg not found. Install it (for example 'apt install ffmpeg' or "
            "'brew install ffmpeg'), or reinstall with 'pip install imageio-ffmpeg'."
        ) from exc


def _run(args: list[str | Path]) -> subprocess.CompletedProcess[str]:
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", *map(str, args)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _fail(what: str, proc: subprocess.CompletedProcess[str]) -> UserInputError:
    tail = "\n".join(proc.stderr.strip().splitlines()[-6:])
    return UserInputError(f"ffmpeg failed to {what}:\n{tail}")


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: float
    duration_s: float | None
    has_audio: bool


def probe(path: str | Path) -> VideoInfo:
    """Read basic stream info from a video file."""
    path = Path(path)
    if not path.is_file():
        raise UserInputError(f"video file not found: {path}")
    proc = _run(["-i", path])  # exits non-zero without an output; info is on stderr
    text = proc.stderr
    video = re.search(r"Stream #\S+.*?: Video: (.*)", text)
    if not video:
        raise UserInputError(f"no video stream found in {path} (is it a video file?)")
    line = video.group(1)
    size = re.search(r"(?<![\w.])(\d{2,5})x(\d{2,5})(?![\w.])", line)
    fps = re.search(r"([\d.]+) fps", line) or re.search(r"([\d.]+) tbr", line)
    if not size or not fps:
        raise UserInputError(f"could not read size/frame rate of {path}")
    dur = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    duration = int(dur[1]) * 3600 + int(dur[2]) * 60 + float(dur[3]) if dur else None
    return VideoInfo(
        width=int(size[1]),
        height=int(size[2]),
        fps=float(fps[1]),
        duration_s=duration,
        has_audio=bool(re.search(r"Stream #\S+.*?: Audio:", text)),
    )


def extract_frames(
    video: str | Path, frames_dir: str | Path, size: tuple[int, int] | None = None
) -> int:
    """Decode every frame to `frames_dir/%06d.png` (zero-based, RGB). Returns the frame count.

    `size` = (width, height) rescales every frame (used for inputs above 1920x1080).
    """
    frames_dir = Path(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    scale: list[str | Path] = [] if size is None else ["-vf", f"scale={size[0]}:{size[1]}"]
    proc = _run(
        [
            "-i",
            video,
            *scale,
            "-fps_mode",
            "passthrough",
            "-start_number",
            "0",
            frames_dir / "%06d.png",
        ]
    )
    if proc.returncode != 0:
        raise _fail("extract frames", proc)
    return sum(1 for _ in frames_dir.glob("*.png"))


def extract_audio(video: str | Path, out_wav: str | Path) -> None:
    """Extract audio as 16-bit PCM WAV."""
    proc = _run(["-y", "-i", video, "-vn", "-acodec", "pcm_s16le", out_wav])
    if proc.returncode != 0:
        raise _fail("extract audio", proc)


def encode(
    frames_dir: str | Path,
    out_path: str | Path,
    fps: float,
    audio_path: str | Path | None = None,
    metadata: dict[str, str] | None = None,
    *,
    start_number: int = 0,
) -> None:
    """Encode `frames_dir/%06d.png` to a video. Always tags comment='edited with thunkin'."""
    tags = {"comment": PROVENANCE_COMMENT, **(metadata or {})}
    args: list[str | Path] = [
        "-y",
        "-framerate",
        str(fps),
        "-start_number",
        str(start_number),
        "-i",
        Path(frames_dir) / "%06d.png",
    ]
    if audio_path is not None:
        args += ["-i", audio_path]
    args += [
        "-vf",
        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v",
        "libx264",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
    ]
    if audio_path is not None:
        args += ["-c:a", "aac", "-shortest"]
    for key, value in tags.items():
        args += ["-metadata", f"{key}={value}"]
    args.append(out_path)
    proc = _run(args)
    if proc.returncode != 0:
        raise _fail("encode video", proc)


def read_metadata(path: str | Path) -> dict[str, str]:
    """Container-level metadata tags (used to verify provenance)."""
    proc = _run(["-i", path, "-f", "ffmetadata", "-"])
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line and not line.startswith(";"):
            key, _, value = line.partition("=")
            out[key.lower()] = value
    return out

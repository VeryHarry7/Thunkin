"""Reading and editing `prompts.json` (docs/ARCHITECTURE.md section 3.3)."""

from dataclasses import dataclass, field

from thunkin.errors import UserInputError
from thunkin.io.project import Project
from thunkin.types import PointPrompt


@dataclass
class Prompts:
    """Parsed prompts.json: clicks for the character, its shadow and each occluder."""

    character: list[PointPrompt] = field(default_factory=list)
    shadow: list[PointPrompt] = field(default_factory=list)
    occluders: dict[str, list[PointPrompt]] = field(default_factory=dict)

    @classmethod
    def from_doc(cls, doc: dict) -> "Prompts":
        def pts(items: list[dict]) -> list[PointPrompt]:
            return [
                PointPrompt(int(p["frame"]), int(p["x"]), int(p["y"]), int(p["label"]))
                for p in items
            ]

        return cls(
            character=pts(doc.get("character", [])),
            shadow=pts(doc.get("shadow", [])),
            occluders={k: pts(v) for k, v in doc.get("occluders", {}).items()},
        )

    def to_doc(self) -> dict:
        def items(ps: list[PointPrompt]) -> list[dict]:
            return [{"frame": p.frame, "x": p.x, "y": p.y, "label": p.label} for p in ps]

        doc: dict = {"character": items(self.character)}
        if self.shadow:
            doc["shadow"] = items(self.shadow)
        if self.occluders:
            doc["occluders"] = {k: items(v) for k, v in self.occluders.items()}
        return doc


def load_prompts(project: Project, shot_id: str, char_id: str) -> Prompts:
    path = project.prompts_path(shot_id, char_id)
    if not path.is_file():
        raise UserInputError(
            f"no clicks yet for {shot_id}/{char_id} ({path} is missing); "
            "add one with `thunkin segment add-click`"
        )
    return Prompts.from_doc(project.read_doc("prompts", path))


def parse_kind(kind: str) -> tuple[str, str | None]:
    """'character' | 'shadow' | 'occluder:<id>' -> (kind, occ_id)."""
    if kind in ("character", "shadow"):
        return kind, None
    if kind.startswith("occluder:") and len(kind) > len("occluder:"):
        occ_id = kind.split(":", 1)[1]
        if not occ_id.replace("_", "").replace("-", "").isalnum():
            raise UserInputError(f"occluder id must be letters, digits, '-' or '_': {occ_id!r}")
        return "occluders", occ_id
    raise UserInputError(f"--kind must be character, shadow or occluder:<id>, got {kind!r}")


def add_click(
    project: Project,
    shot_id: str,
    char_id: str,
    click: PointPrompt,
    kind: str = "character",
) -> Prompts:
    """Append one click to prompts.json (creating it if needed) and return the new prompts."""
    span = project.shot(shot_id)
    if not span.start_frame <= click.frame <= span.end_frame:
        raise UserInputError(
            f"frame {click.frame} is outside shot {shot_id} [{span.start_frame}, {span.end_frame}]"
        )
    if not (0 <= click.x < project.width and 0 <= click.y < project.height):
        raise UserInputError(
            f"click ({click.x}, {click.y}) is outside the {project.width}x{project.height} frame"
        )
    if click.label not in (0, 1):
        raise UserInputError(f"label must be 1 (include) or 0 (exclude), got {click.label}")
    kind_name, occ_id = parse_kind(kind)
    path = project.prompts_path(shot_id, char_id)
    prompts = load_prompts(project, shot_id, char_id) if path.is_file() else Prompts()
    if kind_name == "character":
        prompts.character.append(click)
    elif kind_name == "shadow":
        prompts.shadow.append(click)
    else:
        assert occ_id is not None
        prompts.occluders.setdefault(occ_id, []).append(click)
    project.write_doc("prompts", path, prompts.to_doc())
    return prompts

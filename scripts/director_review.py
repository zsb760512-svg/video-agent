"""Build the local director review without exposing private analysis fields."""
import json
import os
from pathlib import Path


TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "director_review.html"


def write(folder: Path, board: dict, original: Path, movie: Path) -> Path:
    """Write a standalone HTML review beside the storyboard, using local media links."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / "review.html"
    if page.is_symlink() or page in (Path(original).resolve(), Path(movie).resolve()):
        raise ValueError("审片页路径与已有素材冲突。")

    def relative(path):
        return Path(os.path.relpath(path, folder)).as_posix()

    def time_span(item):
        return dict(id=item["id"], start=float(item["start"]), end=float(item["end"]))

    data = dict(board_id=board["board_id"], duration=float(board["duration"]), fps=float(board["fps"]),
                original=relative(original), movie=relative(movie), chapters=[], shots=[])
    for chapter in board["chapters"]:
        data["chapters"].append(dict(**time_span(chapter), title=chapter["title"]))
    for shot in board["shots"]:
        if type(shot["enabled"]) is not bool:
            raise ValueError("镜头的 enabled 必须为布尔值。")
        actions = [dict(at=float(action["at"]), label=action["label"]) for action in shot.get("actions", [])]
        data["shots"].append(dict(**time_span(shot), chapter=shot["chapter"], kind=shot["kind"],
                                  quote=shot.get("quote", ""), reason=shot.get("reason", ""),
                                  actions=actions, labels=shot.get("labels", []), enabled=shot["enabled"]))
    # Escape HTML delimiters even in quoted text to prevent accidental script termination.
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page.write_text(TEMPLATE.read_text("utf-8").replace("__BOARD__", payload), encoding="utf-8")
    return page

"""Group appearances and retain their original stills."""
import json
import os
from dataclasses import asdict
from functools import lru_cache

from .engines import Hit
from .evidence_lock import lock_evidence
from .search import Candidate


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, indent=2)
        target.write("\n")
    temporary.replace(path)


def timestamp_fields(prefix, stamp, origin, pts, time_base, number):
    return {f"{prefix}timestamp_ms": round((stamp - origin) * 1000) if stamp is not None else None,
            f"{prefix}pts": pts,
            f"{prefix}time_base": str(time_base) if time_base is not None else None,
            f"{prefix}frame": number}


class Evidence:
    def __init__(self, output, classifier=None):
        self.frames = output / "frames"
        self.rows = []
        self.active = {}
        self.frame_refs = {}
        self.saved = set()
        self.hit_frames = 0
        self.classify = lru_cache(maxsize=2048)(classifier.score) if classifier is not None else None
        self.relevance = {} if self.classify is not None else None
        self.appearance_relevance = {}
        self.preserved = False

    def __enter__(self):
        self.frames.mkdir(parents=True, exist_ok=True)
        try:
            self.lock_fd = lock_evidence(self.frames)
        except BlockingIOError as error:
            raise ValueError("Ya hay un análisis usando esta carpeta de fotogramas.") from error
        try:
            if any(self.frames.iterdir()):
                raise ValueError("La carpeta de fotogramas del análisis debe estar vacía.")
        except BaseException:
            os.close(self.lock_fd)
            raise
        return self

    def __exit__(self, error_type, error, traceback):
        try:
            if error_type is not None and not self.preserved:
                for name in self.saved:
                    (self.frames / name).unlink(missing_ok=True)
        finally:
            os.close(self.lock_fd)

    def preserve(self):
        write_json(self.frames.parent / "partial.json", {
            "detections": self.rows, "evidence_images": len(self.frame_refs),
        })
        self.preserved = True

    def size(self):
        return sum((self.frames / name).stat().st_size for name in self.frame_refs)

    def add(self, image, best, position):
        self.hit_frames += bool(best)
        current = {}
        image_name = f"{position[-1]}.png"
        saved = False
        for value, raw_hit in best.items():
            hit = raw_hit if isinstance(raw_hit, Hit) else Hit(*raw_hit)
            previous = self.active.get(value)
            row, best_score = previous if previous is not None else (None, None)
            if row is None:
                row = dict(id=len(self.rows) + 1, text=value, samples=0,
                           **timestamp_fields("first_", *position))
                self.rows.append(row)
            row.update(timestamp_fields("last_", *position))
            row["samples"] += 1
            if self.classify is not None:
                relevance = self.classify(Candidate(value, hit.line))
                previous_appearance = self.appearance_relevance.get(row["id"])
                if previous_appearance is None or relevance.score > previous_appearance.score:
                    self.appearance_relevance[row["id"]] = relevance
                previous_relevance = self.relevance.get(value)
                if previous_relevance is None or relevance.score > previous_relevance.score:
                    self.relevance[value] = relevance
            score = (-hit.priority, hit.confidence)
            if best_score is not None and score <= best_score:
                current[value] = (row, best_score)
                continue
            current[value] = (row, score)
            if not saved:
                path = self.frames / image_name
                with path.open("xb") as target:
                    self.saved.add(image_name)
                    image.save(target, format="PNG", compress_level=1)
                saved = True
            self.frame_refs[image_name] = self.frame_refs.get(image_name, 0) + 1
            if previous_name := row.get("image"):
                self.frame_refs[previous_name] -= 1
                if self.frame_refs[previous_name] == 0:
                    (self.frames / previous_name).unlink()
                    self.saved.remove(previous_name)
                    del self.frame_refs[previous_name]
            row.update(confidence=hit.confidence, ocr_line=hit.line, image=image_name,
                       **timestamp_fields("", *position))
            if hit.sources:
                row["ocr_sources"] = [asdict(source) for source in hit.sources]
            else:
                row.pop("ocr_sources", None)
        self.active = current


def group_detections(rows, relevance=None, *, checkpoint=lambda: None):
    """Index literal results while keeping the original appearance IDs intact."""
    by_text = {}
    for row in rows:
        checkpoint()
        text = row["text"]
        group = by_text.get(text)
        if group is None:
            score = relevance[text] if relevance is not None else None
            group = by_text[text] = dict(id=len(by_text) + 1, text=text, appearance_ids=[], frames=0,
                                         relevance=score.score if score is not None else None,
                                         reasons=list(score.reasons) if score is not None else [])
        group["appearance_ids"].append(row["id"])
        group["frames"] += row["samples"]
    groups = list(by_text.values())
    if relevance is not None:
        groups.sort(key=lambda group: (-group["relevance"], group["id"]))
    return dict(unique_count=len(groups), appearance_count=len(rows), results=groups)

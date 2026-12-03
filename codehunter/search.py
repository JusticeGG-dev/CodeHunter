"""Portable search profiles and local ranking for text observations."""
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

WORD = re.compile(r"[^\W_]+", re.UNICODE)
TOKEN = re.compile(r"[^\W_]+(?:[-_][^\W_]+)*", re.UNICODE)
CODE_WORDS = frozenset("code codes código códigos codigo codigos alphanumeric alfanumérico alfanumerico".split())
STOP_WORDS = frozenset(
    "a an and as at by for from in is of on or the to with "
    "al como con de del el en la las los o para por que se un una y "
    "busca buscar encuentra find look search".split()
)


def clean(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


@dataclass(frozen=True)
class SearchProfile:
    description: str = ""
    examples: tuple[str, ...] = ()
    negative_context: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, value):
        if not isinstance(value, Mapping) or value.keys() - {"description", "examples", "negative_context"}:
            raise ValueError("Perfil de búsqueda inválido.")
        description = value.get("description", "")
        examples = value.get("examples", ())
        negative_context = value.get("negative_context", ())
        if not isinstance(description, str) or len(description) > 240:
            raise ValueError("La descripción admite hasta 240 caracteres.")
        if (not isinstance(examples, (list, tuple)) or len(examples) > 12 or
                any(not isinstance(item, str) or len(item) > 80 for item in examples)):
            raise ValueError("Usa hasta 12 ejemplos de hasta 80 caracteres cada uno.")
        if (not isinstance(negative_context, (list, tuple)) or len(negative_context) > 8 or
                any(not isinstance(item, str) or len(item) > 64 for item in negative_context)):
            raise ValueError("Usa hasta 8 frases de contexto negativo de hasta 64 caracteres.")
        description = clean(description)
        examples = tuple(dict.fromkeys(clean(item) for item in examples if item.strip()))
        if not description and not examples:
            raise ValueError("Escribe una descripción o añade un ejemplo de búsqueda.")
        negative_context = tuple(dict.fromkeys(clean(item) for item in negative_context if item.strip()))
        return cls(description, examples, negative_context)

    def as_dict(self):
        result = {"description": self.description, "examples": list(self.examples)}
        if self.negative_context:
            result["negative_context"] = list(self.negative_context)
        return result


@dataclass(frozen=True)
class Candidate:
    text: str
    context: str = ""


@dataclass(frozen=True)
class Relevance:
    score: float
    reasons: tuple[str, ...] = ()

    def __post_init__(self):
        if not math.isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("La relevancia debe estar entre 0 y 1.")


class Classifier(Protocol):
    def score(self, candidate: Candidate) -> Relevance:
        """Return a ranking score independent of the recognition confidence."""
        ...


def example_pattern(examples):
    if not examples:
        return None
    alternatives = "|".join(re.escape(item) for item in sorted(examples, key=len, reverse=True))
    return re.compile(r"(?<![\w-])(?:" + alternatives + r")(?![\w-])", re.IGNORECASE)


def tokens(line, literals=None):
    """Keep the original OCR line and expose embedded code-like spans."""
    line = clean(line)
    if not line:
        return
    parts = dict.fromkeys([line])
    parts.update(dict.fromkeys(part for part in TOKEN.findall(line) if code_like(part)))
    if literals is not None:
        parts.update(dict.fromkeys(match[0] for match in literals.finditer(line)))
    yield from parts


def rank_text(text, classifier, literals=None):
    """Return the best local relevance for the line or one of its literal candidates."""
    return max((classifier.score(Candidate(part, text)) for part in tokens(text, literals)),
               key=lambda relevance: relevance.score, default=Relevance(0.0))


def code_like(text):
    return 3 <= len(text) <= 80 and (
        any(char.isdecimal() for char in text) or "-" in text or "_" in text or text.isupper()
    )


def code_format(text):
    if not TOKEN.fullmatch(text) or not code_like(text):
        return ()
    return tuple(
        part if part in ("-", "_") else (len(part), part.isalpha(), part.isdecimal())
        for part in re.split("([-_])", text)
    )


def words(text):
    return set(WORD.findall(text.casefold()))


class RulesClassifier:
    """Rank literal examples, code formats and words from a description."""

    def __init__(self, profile: SearchProfile):
        self.examples = {item.casefold() for item in profile.examples}
        self.negative_context = example_pattern(profile.negative_context)
        self.formats = {code_format(item) for item in profile.examples}
        self.formats.discard(())
        terms = words(profile.description)
        self.code_query = bool(terms & CODE_WORDS or self.formats)
        self.terms = terms - STOP_WORDS - CODE_WORDS or terms - STOP_WORDS

    def score(self, candidate: Candidate) -> Relevance:
        negative = self.negative_context is not None and (
            self.negative_context.search(clean(candidate.context)) or self.negative_context.search(clean(candidate.text))
        )
        if clean(candidate.text).casefold() in self.examples:
            if negative:
                return Relevance(0.25, ("example", "negative_context"))
            return Relevance(1.0, ("example",))
        if code_format(candidate.text) in self.formats:
            score, reasons = 0.72, ["format"]
        elif self.code_query and TOKEN.fullmatch(candidate.text) and code_like(candidate.text):
            score, reasons = 0.20, ["code_shape"]
        else:
            score, reasons = 0.0, []

        if self.terms:
            direct = self.terms & words(candidate.text)
            nearby = (self.terms - direct) & words(candidate.context)
            if direct:
                score += 0.58 * len(direct) / len(self.terms)
                reasons.append("description")
            if nearby:
                score += 0.24 * len(nearby) / len(self.terms)
                reasons.append("context")
        if score and negative:
            score *= 0.25
            reasons.append("negative_context")
        return Relevance(min(round(score, 4), 0.99), tuple(reasons))

"""Similar-wording search without a model: hashed word and character n-grams.

Each event becomes a sparse vector. Its features are the words (stop words
left out, endings trimmed), pairs of neighbouring words and the three-letter
pieces of each word, so "caching", "cached" and "cache" share most of their
features. Features are hashed into a fixed space (crc32, the same on every
machine and every run) and the vector is scaled to length 1, so the dot
product of two vectors is their cosine similarity.

Pure Python: no download, no new dependency, nothing leaves the machine.
"""
from __future__ import annotations

import hashlib
import math
import re
import sys
import unicodedata
import zlib
from array import array
from itertools import pairwise

from hivemind.models import Event

# Bump when the features change: a cached vector's key carries it.
VERSION = 1
DIMENSIONS = 1 << 20
_MASK = DIMENSIONS - 1

_WORD = re.compile(r"[^\W_]+")
STOP_WORDS = frozenset(
    "a an and are as at be been but by can did do does for from had has have "
    "i if in into is it its me my no not of on or our so than that the their "
    "them then there these they this to too was we were what when which who "
    "will with would you your".split()
)
WORD_WEIGHT = 1.0
PAIR_WEIGHT = 0.5
# Shared by all of a word's pieces, so a long word does not outweigh a short one.
PIECES_WEIGHT = 1.0

_SUFFIXES = (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("ly", ""))
_KEEP_DOUBLE = frozenset("aeiouylsz")
# 'I' is four bytes on every platform Python supports; 'L' is the fallback.
_SLOT_TYPE = "I" if array("I").itemsize == 4 else "L"

Vector = dict[int, float]


def _fold(text: str) -> str:
    """Lower case without accents: "Café" and "cafe" are the same word."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def words(text: str) -> list[str]:
    return [word for word in _WORD.findall(_fold(text)) if word not in STOP_WORDS]


def _drop_final_e(word: str) -> str:
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def stem(word: str) -> str:
    """A crude English stem, so "caching", "cached" and "cache" meet.

    Deliberately small: related forms only have to collide more often than
    not. Words of four letters or fewer are left alone.
    """
    if len(word) <= 4 or word.isdigit():
        return word
    for suffix, replacement in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            base = word[: -len(suffix)] + replacement
            if len(base) > 3 and base[-1] == base[-2] and base[-1] not in _KEEP_DOUBLE:
                base = base[:-1]  # "logging" -> "logg" -> "log"
            return _drop_final_e(base)
    if word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return _drop_final_e(word)


def _slot(feature: str) -> int:
    return zlib.crc32(feature.encode("utf-8")) & _MASK


def vectorize(text: str) -> Vector:
    """The unit-length feature vector of `text`; empty when it has no words."""
    counts: dict[int, float] = {}

    def add(feature: str, weight: float) -> None:
        slot = _slot(feature)
        counts[slot] = counts.get(slot, 0.0) + weight

    found = words(text)
    stems = [stem(word) for word in found]
    for word, base in zip(found, stems):
        add("w:" + base, WORD_WEIGHT)
        padded = f"<{word}>"
        pieces = [padded[i:i + 3] for i in range(len(padded) - 2)]
        for piece in pieces:
            add("c:" + piece, PIECES_WEIGHT / len(pieces))
    for first, second in pairwise(stems):
        add(f"p:{first} {second}", PAIR_WEIGHT)

    # Sublinear: a word said five times is not five times as relevant.
    weighted = {
        slot: 1.0 + math.log(value) if value > 1.0 else value
        for slot, value in counts.items()
    }
    norm = math.sqrt(sum(value * value for value in weighted.values()))
    if not norm:
        return {}
    return {slot: value / norm for slot, value in weighted.items()}


def cosine(query: Vector, document: Vector) -> float:
    """Cosine similarity of two unit vectors (0 when either is empty)."""
    if len(query) > len(document):
        query, document = document, query
    return sum(value * document.get(slot, 0.0) for slot, value in query.items())


def event_text(event: Event) -> str:
    """What an event is compared on: the fields keyword search reads."""
    return " ".join(
        part for part in (event.summary, event.notes, event.location, *event.files) if part
    )


def cache_key(text: str) -> str:
    """A stored vector's key. It changes with the text and with VERSION."""
    return hashlib.sha1(f"{VERSION}\0{text}".encode()).hexdigest()


def pack(vector: Vector) -> tuple[bytes, bytes]:
    """Two blobs for SQLite: the slots and their values, little-endian."""
    slots = array(_SLOT_TYPE, sorted(vector))
    values = array("f", (vector[slot] for slot in slots))
    if sys.byteorder == "big":
        slots.byteswap()
        values.byteswap()
    return slots.tobytes(), values.tobytes()


def unpack(slot_blob: bytes, value_blob: bytes) -> Vector:
    slots, values = array(_SLOT_TYPE), array("f")
    slots.frombytes(slot_blob)
    values.frombytes(value_blob)
    if sys.byteorder == "big":
        slots.byteswap()
        values.byteswap()
    if len(slots) != len(values):
        raise ValueError("vector blobs do not match")
    return dict(zip(slots, values))

"""Search-key normalisation shared by the database builder and the app."""
import re
import unicodedata

# Of the database; to be raised whenever build_db.py changes what the app must understand.
FORMAT = "1"

_X = {"cx": "ĉ", "gx": "ĝ", "hx": "ĥ", "jx": "ĵ", "sx": "ŝ", "ux": "ŭ"}


_HAT = {**_X, **{k.upper(): v.upper() for k, v in _X.items()},
        **{k.capitalize(): v.upper() for k, v in _X.items()},
        **{k[0] + "X": v for k, v in _X.items()}}
_PLAIN = {v: k[0] for k, v in _HAT.items()}


def from_x(s):
    """cx gx hx jx sx ux -> ĉ ĝ ĥ ĵ ŝ ŭ, keeping upper and lower case."""
    return re.sub("[cghjsuCGHJSU][xX]", lambda m: _HAT[m.group()], s)


def to_x(s):
    """The reverse: ĉ -> cx."""
    return "".join(_PLAIN[c] + "x" if c in _PLAIN else c for c in s)


def x_pair(two):
    """Replacement for the two characters just typed, or None: cx -> ĉ, and ĉx -> cx (undo)."""
    if two in _HAT:
        return _HAT[two]
    if len(two) == 2 and two[0] in _PLAIN and two[1] in "xX":
        return _PLAIN[two[0]] + two[1]


def fold(s):
    """Lower-case and drop Latin/Greek/Cyrillic accents.

    Only U+0300-036F is removed: Thai or Hindi vowel signs are combining marks
    too, and must stay.
    """
    s = unicodedata.normalize("NFD", s.casefold())
    s = "".join(c for c in s if not "\u0300" <= c <= "\u036f")
    return " ".join(unicodedata.normalize("NFC", s).split())


ALPHABET = "abcĉdefgĝhĥijĵklmnopqrsŝtuŭvwxyz"
_ORDER = {ord(c): chr(100 + i) for i, c in enumerate(ALPHABET)}


def eo_order(s):
    """Sort key following the Esperanto alphabet; punctuation is ignored."""
    s = "".join(c if c in ALPHABET else fold(c) or " " for c in s.lower()
                if c.isalnum() or c == " ")
    return s.strip().translate(_ORDER)


def thai_order(s):
    """Dictionary order for Thai: by consonant before a leading vowel, tone marks last."""
    s = re.sub(r"[^\u0e00-\u0e7f0-9a-z ]", "", s.lower()).strip()
    s = re.sub("([\u0e40-\u0e44])([\u0e01-\u0e2e])", r"\2\1", s)
    return re.sub("[\u0e47-\u0e4c]", "", s), s

"""From a word in a text to its dictionary form: hundojn -> hundo, cedis -> cedi."""
import re

PREFIXES = ("mal", "re", "ek", "dis", "mis", "ge", "pra", "bo", "eks", "fi", "ne", "sen")
NUMBER = re.compile("(du|tri|kvar|kvin|ses|sep|ok|naŭ)(dek|cent)")
SUFFIXES = ("aĉ", "ad", "aĵ", "an", "ar", "ebl", "ec", "eg", "ej", "em", "end", "er", "estr", "et",
            "id", "ig", "iĝ", "il", "in", "ind", "ing", "ism", "ist", "obl", "on", "op", "uj", "ul",
            "um")
PARTICIPLES = ("ant", "int", "ont", "at", "it", "ot")
# which forms of the same stem to try, by the ending of the word
FORMS = {"o": "oiae", "a": "aoie", "e": "eaoi", "i": "ioae"}


def split(word):
    """(stem, kind of ending) or None: hundojn -> hund, o; cedis -> ced, i."""
    for end in ("as", "is", "os", "us", "u"):
        if word.endswith(end) and len(word) > len(end) + 1:
            return word[:-len(end)], "i"
    base = word[:-1] if word.endswith("n") else word
    base = base[:-1] if base.endswith("j") else base
    if len(base) > 2 and base[-1] in FORMS:
        return base[:-1], base[-1]


def simple(word):
    """Dictionary forms that differ from the word only by grammatical endings."""
    out = [word]
    if word.endswith("n"):
        out.append(word[:-1])                 # min -> mi, tien -> tie
        if word.endswith("jn"):
            out.append(word[:-2])             # tiujn -> tiu
    elif word.endswith("j"):
        out.append(word[:-1])
    parts = split(word)
    if parts:
        stem, kind = parts
        out += [stem + f for f in FORMS[kind]]
        for p in PARTICIPLES:
            if stem.endswith(p) and len(stem) > len(p) + 1:
                out.append(stem[:-len(p)] + "i")
    return list(dict.fromkeys(out))


def lemma(word, known):
    """Dictionary words that explain the word, [] if none; several are the parts of a compound.

    known(w) tells whether w is a headword.
    """
    word = word.lower().replace("’", "'")
    if word.endswith("'"):
        word = "la" if word == "l'" else word[:-1] + "o"

    def first(w):
        return next((c for c in simple(w) if known(c)), None)

    number = NUMBER.fullmatch(word)
    if number and not known(word):
        return list(number.groups())
    level, seen = [word], {word}
    for _ in range(4):                        # each round takes off one more affix
        for w in level:
            hit = first(w)
            if hit:
                return [hit]
        after = []
        for w in level:
            parts = split(w)
            if not parts:
                continue
            stem, kind = parts
            shorter = [stem[:-len(x)] + kind for x in SUFFIXES + PARTICIPLES
                       if stem.endswith(x) and len(stem) > len(x) + 1]
            shorter += [w[len(x):] for x in PREFIXES if w.startswith(x) and len(stem) > len(x) + 1]
            after += [s for s in shorter if s not in seen and not seen.add(s)]
        level = after
    parts = split(word)
    if parts:
        places = range(3, len(parts[0]) - 2)   # the longest second part first
        # signo-pozicio before sign-opozicio: a whole word as first part is the better sign
        for head_of in (lambda s: s if known(s) else None, lambda s: first(s + "o")):
            for i in places:
                head = head_of(word[:i])
                tail = head and first(word[i:])
                if tail:
                    return [head, tail]
    return []

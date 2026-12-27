#!/usr/bin/env python3
"""Convert Reta Vortaro XML articles to a SQLite database.

usage: build_db.py REVO_FONTO_DIR VOKO_GRUNDO_DIR OUT.db
REVO_FONTO_DIR must contain revo/ and dtd/ (dtd/ comes from voko-grundo).
"""
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import zlib
from html import escape
from multiprocessing import Pool

from lxml import etree

APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)
from textkey import FORMAT, fold

REF_LABEL = {"vid": "vidu", "hom": "homonimo", "dif": "difino", "sin": "sinonimo",
             "ant": "antonimo", "super": "speco de", "sub": "subspeco", "prt": "parto",
             "malprt": "parto de", "lst": "listo", "ekz": "ekzemplo"}
REF_SIGN = {"sin": "= ", "ant": "≠ ", "super": "↗ ", "sub": "↘ ", "dif": "= "}
# elements that carry nothing readable here (images, bookkeeping)
SKIP = {"adm", "bld", "tezrad", "tez", "mrk"}
ITALIC = {"nom", "nac", "em"}
# subjects shown by their vignette, app/smb/CODE.png
ICONS = {f[:-4] for f in os.listdir(os.path.join(APP, "smb")) if f.endswith(".png")}
SENSES = {}
NAMES = {}


def parse(path):
    p = etree.XMLParser(load_dtd=True, resolve_entities=True, no_network=True,
                        remove_comments=True, remove_pis=True)
    return etree.parse(path, p).getroot()


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def codes(path, tag):
    return {e.get("kodo"): norm(e.text or "") for e in parse(path).iter(tag)}


def icon(name, tip):
    """An image of app/smb/ with a text that appears under the mouse.

    Qt starts a new line after a block only for text, hence the zero-width space.
    """
    return '&#8203;<img src="smb:%s" title="%s" style="vertical-align:middle">' % (name, escape(tip))


def roman(n):
    out = ""
    for v, s in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out, n = out + s, n - v
    return out


def number(root):
    """Displayed sense number for every snc/subsnc: element -> label."""
    nums = {}
    for holder in root.iter("drv", "art", "subart"):
        sncs = [s for s in holder.iter("snc")
                if next(s.iterancestors("drv", "subart", "art")) is holder]
        for i, s in enumerate(sncs, 1):
            label = str(i) if len(sncs) > 1 else ""
            nums[s] = label
            for j, sub in enumerate(s.findall("subsnc")):
                nums[sub] = label + chr(97 + j)
    return nums


def scan(path):
    """Pass 1: sense numbers by mrk, needed by <sncref/> in other articles.

    Only the structure matters, so the slow DTD (character entities) is skipped.
    """
    p = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True, recover=True,
                        remove_comments=True, remove_pis=True)
    root = etree.parse(path, p).getroot()
    return {e.get("mrk"): n for e, n in number(root).items() if e.get("mrk") and n}


class Article:
    def __init__(self, path):
        self.file = os.path.basename(path)[:-4]
        self.root = parse(path)
        self.art = self.root.find(".//art")
        self.nums = number(self.root)
        self.rads = {}
        for r in self.art.iter("rad"):
            self.rads.setdefault(r.get("var"), norm("".join(r.itertext())))
        self.rad = self.rads.get(None) or next(iter(self.rads.values()), "")
        self.words = []      # (lng, word, head, anchor)
        self.trans = []      # list of {lng: [html, ...]}
        self.anchors = 0
        self.head = ""

    # ---- plain text -------------------------------------------------
    def tld(self, e):
        r = self.rads.get(e.get("var"), self.rad)
        return e.get("lit") + r[1:] if e.get("lit") else r

    def text(self, e, drop=()):
        out = [e.text or ""]
        for c in e:
            if c.tag == "tld":
                out.append(self.tld(c))
            elif c.tag not in drop:
                out.append(self.text(c, drop))
            out.append(c.tail or "")
        return "".join(out)

    def heads(self, kap):
        """Headword followed by its variants."""
        main = norm(self.text(kap, ("ofc", "fnt", "var"))).replace("/", "")
        out = [w.strip() for w in main.split(",") if w.strip()]
        for v in kap.findall("var"):
            out += self.heads(v.find("kap"))
        return out

    # ---- html -------------------------------------------------------
    def inner(self, e, ctx):
        out = [escape(e.text or "", False)]
        for c in e:
            out.append(self.html(c, ctx))
            out.append(escape(c.tail or "", False))
        return "".join(out)

    def anchor(self, e):
        m = e.get("mrk")
        if not m or m.startswith("$"):
            self.anchors += 1
            m = "%s.#%d" % (self.file, self.anchors)
        return m

    def sncref(self, e):
        cel = e.get("ref")
        if not cel:
            p = next(e.iterancestors("ref"), None)
            cel = p.get("cel") if p is not None else None
        n = SENSES.get(cel, "")
        return "<sup>%s</sup>" % n if n else ""

    def add_trd(self, t, lng, ctx):
        """Index one translation; return its html."""
        shown = norm(self.text(t, ("ofc", "baz")))
        if not shown or not lng:
            return ""
        plain = norm(self.text(t, ("klr", "pr", "ofc", "baz")))
        forms = [plain] + [norm(self.text(i, ("klr",))) for i in t.iter("ind", "mll")]
        forms += [norm(self.text(i)) for i in t.iter("pr")]
        for w in dict.fromkeys(forms):
            if w:
                self.words.append((lng, w, ctx["head"], ctx["anchor"]))
        return norm(self.trd_html(t))

    def trd_html(self, t):
        out = [escape(t.text or "", False)]
        for c in t:
            body = self.trd_html(c)
            if c.tag in ("klr", "pr"):
                body = '<span class="klr">%s</span>' % body
            elif c.tag == "tld":
                body = self.tld(c)
            elif c.tag in ("ofc", "baz"):
                body = ""
            out += [body, escape(c.tail or "", False)]
        return "".join(out)

    def block(self, e, ctx, body):
        """Add the placeholder for the translations collected in ctx.

        They go above the text (long articles bury them otherwise), but below an example.
        """
        if not ctx["trd"]:
            return body
        self.trans.append(ctx["trd"])
        kind = {"ekz": "e", "snc": "s", "subsnc": "s"}.get(e.tag, "")
        mark = "<!--T%d%s-->" % (len(self.trans) - 1, kind)
        return body + mark if kind == "e" else mark + body

    def html(self, e, ctx):
        t = e.tag
        if t in SKIP:
            return ""
        if t == "tld":
            return escape(self.tld(e), False)
        if t == "sncref":
            return self.sncref(e)
        if t in ("trd", "trdgrp"):
            lng = e.get("lng")
            trds = [e] if t == "trd" else e.findall("trd")
            shown = [h for h in (self.add_trd(x, lng, ctx) for x in trds) if h]
            if ctx["inline"]:
                return "<i>%s</i>" % ", ".join(shown)
            if shown:
                ctx["trd"].setdefault(lng, []).extend(shown)
            return ""
        if t == "ekz":
            anchor = self.anchor(e)
            drop = ("fnt", "trd", "trdgrp", "klr", "uzo", "ref", "refgrp")
            inds = [norm(self.text(i, ("klr",))) for i in e.iter("ind")
                    if next(i.iterancestors("trd", "ekz")) is e]
            head = inds[0] if inds else norm(self.text(e, drop)).strip(" ,;.:")
            c = {"head": head or ctx["head"], "anchor": anchor, "trd": {}, "inline": False}
            for i in inds:
                self.words.append(("eo", i, i, anchor))
            body = self.block(e, c, self.inner(e, c))
            return '<div class="ekz"><a name="%s"></a>%s</div>' % (escape(anchor), body)
        if t == "dif":
            c = dict(ctx, inline=True)
            return '<span class="dif">%s</span>' % self.inner(e, c)
        if t in ("snc", "subsnc"):
            anchor = self.anchor(e)
            c = {"head": ctx["head"], "anchor": anchor, "trd": {}, "inline": False}
            n = self.nums.get(e, "")
            if t == "subsnc":
                n = n.lstrip("0123456789") + ")"
            elif n:
                n += "."
            body = self.block(e, c, self.inner(e, c))
            num = '<b class="num">%s</b> ' % n if n else ""
            return '<div class="%s"><a name="%s"></a>%s%s</div>' % (t, escape(anchor), num, body)
        if t == "subdrv":
            c = dict(ctx, trd={}, inline=False)
            return "<div>%s</div>" % self.block(e, c, self.inner(e, c))
        if t == "drv":
            return self.drv(e)
        if t == "subart":
            i = [x for x in e.getparent() if x.tag == "subart"].index(e) + 1
            c = dict(ctx, trd={}, inline=False)
            return "<h3>%s.</h3>%s" % (roman(i), self.block(e, c, self.inner(e, c)))
        if t == "ref":
            sign = ""
            if e.getparent().tag != "refgrp":
                tip = e.get("tip")
                if next(e.iterancestors("dif", "ekz", "rim", "klr"), None) is None:
                    return '<div class="ref"><span class="lbl">%s:</span> %s</div>' % (
                        REF_LABEL.get(tip, "vidu"), self.link(e, ctx))
                sign = REF_SIGN.get(tip, "")
            return sign + self.link(e, ctx)
        if t == "refgrp":
            body = self.inner(e, ctx)
            if next(e.iterancestors("dif", "ekz", "rim", "klr"), None) is not None:
                return body
            return '<div class="ref"><span class="lbl">%s:</span> %s</div>' % (
                REF_LABEL.get(e.get("tip"), "vidu"), body)
        if t == "uzo":
            code = norm(self.text(e))
            name = NAMES.get(e.get("tip"), {}).get(code, code)
            if e.get("tip") == "fak" and code in ICONS:
                return icon(code, name) + " "
            return '<span class="uzo">[%s]</span> ' % escape(name, False)
        if t == "gra":
            return '<span class="uzo">(%s)</span> ' % self.inner(e, ctx)
        if t == "fnt":
            parts = []
            for c in e.iter("bib", "aut", "vrk", "lok"):
                s = norm(self.text(c))
                if c.tag == "bib":
                    s = NAMES["bib"].get(s, s)
                if s:
                    parts.append(s)
            s = ", ".join(parts) or norm(self.text(e))
            if not s:
                return ""
            # a book for the sources of examples; those of words, senses and remarks (mostly
            # dictionaries) and La Bona Lingvo stay readable
            if next(e.iterancestors("ekz"), None) is not None and "la bona lingvo" not in s.lower():
                return " " + icon("fnt", s)
            return ' <span class="fnt">[%s]</span>' % escape(s, False)
        if t == "ofc":
            return "<sup>%s</sup>" % self.inner(e, ctx)
        if t == "klr":
            return '<span class="klr">%s</span>' % self.inner(e, ctx)
        if t == "rim":
            return '<div class="rim"><a name="%s"></a><b>Rim.</b> %s</div>' % (
                escape(self.anchor(e)), self.inner(e, ctx))
        if t == "ind":
            return "<b>%s</b>" % self.inner(e, ctx)
        if t == "ctl":
            return "„%s“" % self.inner(e, ctx)
        if t == "url":
            u = norm(e.get("ref") or e.text or "")
            body = self.inner(e, ctx)
            return '<a href="%s">%s</a>' % (escape(u), body) if u.startswith("http") else body
        if t in ITALIC:
            return "<i>%s</i>" % self.inner(e, ctx)
        if t in ("sup", "sub"):
            return "<%s>%s</%s>" % (t, self.inner(e, ctx), t)
        return self.inner(e, ctx)

    def link(self, e, ctx):
        return '<a href="revo:%s">%s</a>' % (escape(e.get("cel", "")), self.inner(e, ctx))

    def drv(self, e):
        kap = e.find("kap")
        heads = self.heads(kap) or [self.rad]
        anchor = e.get("mrk")
        c = {"head": heads[0], "anchor": anchor, "trd": {}, "inline": False}
        for h in heads:
            self.words.append(("eo", h, h, anchor))
        title = self.inner(kap, c)
        rest = "".join(self.html(x, c) for x in e if x is not kap)
        return '<h2><a name="%s"></a>%s</h2>%s' % (escape(anchor), title, self.block(e, c, rest))

    def run(self):
        kap = self.art.find("kap")
        heads = self.heads(kap) or [self.rad]
        self.head = heads[0]
        c = {"head": heads[0], "anchor": self.file, "trd": {}, "inline": False}
        title = self.inner(kap, c)
        if self.art.find(".//drv") is None:
            for h in heads:
                self.words.append(("eo", h, h, self.file))
        rest = "".join(self.html(x, c) for x in self.art if x is not kap)
        body = '<h1><a name="%s"></a>%s</h1>%s' % (self.file, title, self.block(self.art, c, rest))
        body = re.sub(r"\s+", " ", body)
        body = re.sub(r" ([,;.:?!)])", r"\1", body)
        return (self.file, norm(self.text(kap, ("ofc", "fnt", "var"))),
                zlib.compress(body.encode()),
                zlib.compress(json.dumps(self.trans, ensure_ascii=False).encode()), self.words)


def convert(path):
    try:
        return Article(path).run()
    except Exception as ex:                      # reported and counted by main()
        return (os.path.basename(path), repr(ex))


def init(senses, names):
    SENSES.update(senses)
    NAMES.update(names)


def main(src, grundo, out, date=None, commit=None, progress=None):
    """date and commit of the sources are asked from git if not given."""
    files = sorted(glob.glob(os.path.join(src, "revo", "*.xml")))
    cfg = os.path.join(grundo, "cfg")
    names = {"fak": codes(cfg + "/fakoj.xml", "fako"), "stl": codes(cfg + "/stiloj.xml", "stilo"),
             "bib": {}}
    for v in parse(os.path.join(src, "cfg", "bibliogr.xml")).iter("vrk"):
        t = v.find("tit")
        if v.get("mll") and t is not None:
            names["bib"][v.get("mll")] = norm("".join(t.itertext()))
    senses = {}
    with Pool() as pool:
        for d in pool.imap_unordered(scan, files, 50):
            senses.update(d)
    if os.path.exists(out):
        os.remove(out)
    db = sqlite3.connect(out)
    db.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE lang(code TEXT PRIMARY KEY, name TEXT, n INTEGER);
        CREATE TABLE art(file TEXT PRIMARY KEY, title TEXT, html BLOB, trans BLOB) WITHOUT ROWID;
        CREATE TABLE entry(id INTEGER PRIMARY KEY, file TEXT, anchor TEXT, head TEXT);
        CREATE TABLE word(lng TEXT, key TEXT, word TEXT, entry INTEGER);""")
    entries, seen, bad = {}, set(), []
    with Pool(initializer=init, initargs=(senses, names)) as pool:
        for i, r in enumerate(pool.imap(convert, files, 50), 1):
            if progress and (i % 200 == 0 or i == len(files)):
                progress(i, len(files))
            if len(r) == 2:
                bad.append(r)
                continue
            file, title, html, trans, words = r
            db.execute("INSERT INTO art VALUES(?,?,?,?)", (file, title, html, trans))
            for lng, w, head, anchor in words:
                k = (file, anchor, head)
                if k not in entries:
                    entries[k] = len(entries) + 1
                    db.execute("INSERT INTO entry VALUES(?,?,?,?)", (entries[k],) + k)
                row = (lng, fold(w), w, entries[k])
                if row[1] and row not in seen:
                    seen.add(row)
                    db.execute("INSERT INTO word VALUES(?,?,?,?)", row)
    langs = codes(cfg + "/lingvoj.xml", "lingvo")
    for code, n in db.execute("SELECT lng, count(*) FROM word GROUP BY lng").fetchall():
        db.execute("INSERT INTO lang VALUES(?,?,?)", (code, langs.get(code, code), n))
    if not date:
        date, commit = subprocess.run(["git", "-C", src, "log", "-1", "--format=%cs %H"],
                                      capture_output=True, text=True).stdout.split()
    db.executemany("INSERT INTO meta VALUES(?,?)",
                   [("date", date), ("commit", commit), ("format", FORMAT)])
    db.executescript("CREATE INDEX word_key ON word(key); CREATE INDEX word_lng ON word(lng,key);"
                     "CREATE INDEX entry_anchor ON entry(anchor); ANALYZE;")
    db.commit()
    db.execute("VACUUM")
    db.close()
    print("articles", len(files) - len(bad), "of", len(files), "| words", len(seen),
          "| entries", len(entries), "| data", date)
    for b in bad[:20]:
        print("FAILED", *b)
    return 1 if len(bad) > len(files) // 100 else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))

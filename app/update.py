"""Fetch the newest Reta Vortaro and build a database from it; run by the app as a process.

usage: update.py CURRENT_COMMIT CURRENT_ARTICLES OUT_DIR
Reports on stdout, one line each: "load MB", "build DONE TOTAL", and at the end
"same", "done" or "error TEXT". OUT_DIR/revo.db is replaced only by a complete database.
"""
import fcntl
import json
import os
import re
import shutil
import sqlite3
import ssl
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_db  # noqa: E402

API = "https://api.github.com/repos/revuloj/revo-fonto/commits/HEAD"
TAR = "https://codeload.github.com/revuloj/revo-fonto/tar.gz/"
# the bundled Python does not know where the system keeps its certificates
CA = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
      "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem")


def say(*words):
    print(*words, flush=True)


def fetch(url):
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"]:
        ca = next((p for p in CA if os.path.exists(p)), None)
        if ca:
            ctx.load_verify_locations(ca)
    ask = urllib.request.Request(url, headers={"User-Agent": "Vortujo"})
    return urllib.request.urlopen(ask, timeout=30, context=ctx)


def download(url, path):
    size = 0
    with fetch(url) as r, open(path, "wb") as f:
        while True:
            part = r.read(1 << 18)
            if not part:
                return
            f.write(part)
            if (size + len(part)) >> 20 > size >> 20:
                say("load", (size + len(part)) >> 20)
            size += len(part)


def unpack(path, src):
    """Only the articles and the bibliography, under names made here."""
    for d in ("revo", "cfg"):
        os.makedirs(os.path.join(src, d))
    with tarfile.open(path) as tar:
        for m in tar:
            name = re.fullmatch(r"[^/]+/((?:revo|cfg)/\w[\w.-]*\.xml)", m.name)
            if name and m.isfile():
                with open(os.path.join(src, name.group(1)), "wb") as f:
                    shutil.copyfileobj(tar.extractfile(m), f)


def grundo():
    """cfg/ and dtd/ of voko-grundo: bundled, or as left by build_appimage.sh."""
    for d in (os.path.join(HERE, "grundo"),
              os.path.join(HERE, "..", "build", "grundo", "voko-grundo")):
        if os.path.isdir(d):
            return d
    raise RuntimeError("mankas dosierujo grundo")


def update(commit, articles, out, tmp):
    with fetch(API) as r:
        head = json.load(r)
    sha, date = head["sha"], head["commit"]["committer"]["date"][:10]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise RuntimeError("neatendita respondo de GitHub")
    if sha == commit:
        return "same"
    say("load", 0)
    tar, src, db = (os.path.join(tmp, n) for n in ("revo.tar.gz", "src", "revo.db"))
    download(TAR + sha, tar)
    unpack(tar, src)
    os.remove(tar)
    base = grundo()
    shutil.copytree(os.path.join(base, "dtd"), os.path.join(src, "dtd"))
    failed = build_db.main(src, base, db, date, sha, lambda n, all_: say("build", n, all_))
    con = sqlite3.connect(db)
    n = con.execute("SELECT count(*) FROM art").fetchone()[0]
    con.close()
    if failed or n < articles * 0.9:
        raise RuntimeError("la novaj datumoj ŝajnas nekompletaj")
    os.replace(db, os.path.join(out, "revo.db"))
    return "done"


def main(commit, articles, out):
    os.setsid()      # so that the app can stop this process together with its helpers
    os.nice(10)
    os.makedirs(out, exist_ok=True)
    tmp = os.path.join(out, "tmp")
    with open(os.path.join(out, "lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            say("error alia ĝisdatigo jam funkcias")
            return
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.mkdir(tmp)
            say(update(commit, int(articles), out, tmp))
        except Exception as ex:               # shown to the user by the app
            say("error", " ".join(str(getattr(ex, "reason", ex)).split()) or type(ex).__name__)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])

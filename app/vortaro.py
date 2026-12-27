#!/usr/bin/env python3
"""Vortujo - offline desktop reader for Reta Vortaro (reta-vortaro.de)."""
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import zlib
from functools import lru_cache
from html import escape

from PyQt5.QtCore import (QAbstractListModel, QEvent, QModelIndex, QObject, QPointF, QProcess,
                          QSettings, Qt, QTimer, QTranslator, QUrl, pyqtSignal)
from PyQt5.QtGui import (QColor, QCursor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QIcon,
                         QImage, QKeySequence, QPainter, QPalette, QTextDocument)
from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QComboBox, QDialog,
                             QDialogButtonBox, QFontComboBox, QFormLayout, QLabel, QLineEdit,
                             QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                             QProgressBar, QPushButton, QSpinBox, QSplitter, QTextBrowser, QToolBar, QToolTip,
                             QVBoxLayout, QWidget)

# python -I leaves the script's own folder out of sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lemma import lemma  # noqa: E402
from textkey import ALPHABET, FORMAT, eo_order, fold, from_x, thai_order, to_x, x_pair  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = 300
TRD = {True: "#8fd6a0", False: "#1c6b35"}  # translations
MUTE = {True: "#9aa0a6", False: "#6b7075"}  # secondary text; dark or not
# Qt ships no Esperanto translation; these are the texts its own menus and dialogs show.
QT_EO = {"Undo": "Malfari", "Redo": "Refari", "Cut": "Eltondi", "Copy": "Kopii",
         "Paste": "Alglui", "Delete": "Forigi", "Select All": "Elekti ĉion",
         "Copy Link Location": "Kopii ligilon", "OK": "Bone", "Cancel": "Nuligi",
         "Close": "Fermi"}


class Esperanto(QTranslator):
    def isEmpty(self):
        return False

    def translate(self, context, text, disambiguation=None, n=-1):
        return QT_EO.get((text or "").replace("&", ""), "")


def thousands(n):
    return format(n, ",").replace(",", "\u00a0")


class Dictionary:
    def __init__(self, path):
        self.db = sqlite3.connect("file:%s?mode=ro&immutable=1" % QUrl.toPercentEncoding(
            path, b"/").data().decode(), uri=True)
        self.langs = {c: (n, k) for c, n, k in self.db.execute("SELECT code,name,n FROM lang")}
        meta = dict(self.db.execute("SELECT k,v FROM meta"))
        self.date, self.commit = meta["date"], meta.get("commit", "")
        self.format = meta.get("format")

    def lang_name(self, code):
        return self.langs.get(code, (code, 0))[0]

    def search(self, query, lng=None, prefer=()):
        """Rows (word, lng, head, file, anchor), best match first."""
        typed = " ".join(query.lower().split())
        keys = list(dict.fromkeys(k for k in (
            # to_x: the search field turns "luxury" into "lŭury", and it must still be found
            fold(typed), fold(from_x(typed)), fold(to_x(typed))) if k))
        cols = ("SELECT w.word,w.lng,e.head,e.file,e.anchor,w.key FROM word w "
                "JOIN entry e ON e.id=w.entry WHERE ")
        cond, args = ("w.lng=? AND ", [lng]) if lng else ("", [])
        rows = []
        for key in keys:
            # exact matches are fetched apart so that LIMIT can never cut them off
            rows += self.db.execute(cols + cond + "w.key=?", args + [key])
            rows += self.db.execute(cols + cond + "w.key>? AND w.key<? ORDER BY length(w.key) "
                                    "LIMIT 2000", args + [key, key + "\U0010ffff"])
        if len(rows) < 60:
            # Matches inside a word need a scan; over every language that is too slow while
            # typing, so "all languages" scans Esperanto and the user's own languages.
            scan = [lng] if lng else list(dict.fromkeys(["eo", *prefer]))
            for key in keys:
                if len(key) > 1:
                    rows += self.db.execute(
                        cols + "w.lng IN (%s) AND instr(w.key,?)>1 ORDER BY length(w.key) "
                        "LIMIT 300" % ",".join("?" * len(scan)), scan + [key])
        wanted = {typed, from_x(typed), to_x(typed)}
        order = {c: i for i, c in enumerate(["eo"] + [p for p in prefer if p != "eo"])}

        def rank(r):
            tier = 0 if r[5] in keys else 1 if r[5].startswith(tuple(keys)) else 2
            return (tier, order.get(r[1], 99), r[0].lower() not in wanted, len(r[5]), r[5], r[2])

        out, seen = [], set()
        for r in sorted(rows, key=rank):
            # one line per meaning group: the same word in several senses of a headword
            k = (r[0], r[1], r[2], r[3])
            if k not in seen:
                seen.add(k)
                out.append(r[:5])
                if len(out) == LIMIT:
                    break
        return out

    def words(self, lng):
        """Every word of a language in alphabetical order, as rows like those of search()."""
        rows = self.db.execute(
            "SELECT w.word,w.lng,e.head,e.file,e.anchor FROM word w JOIN entry e ON e.id=w.entry "
            "WHERE w.lng=? ORDER BY w.key", (lng,)).fetchall()
        if lng == "eo":
            # headwords only: the anchors of phrases inside examples have "#" or more dots
            rows = [r for r in rows if "#" not in r[4] and r[4].count(".") < 2]
            rows.sort(key=lambda r: eo_order(r[0]))
        elif lng == "th":
            rows.sort(key=lambda r: thai_order(r[0]))
        return rows

    @lru_cache(maxsize=20000)
    def headword(self, word):
        """(file, anchor) of an Esperanto headword in exactly this spelling, or None."""
        rows = self.db.execute(
            "SELECT w.word,e.file,e.anchor FROM word w JOIN entry e ON e.id=w.entry "
            "WHERE w.lng='eo' AND w.key=? ORDER BY e.id", (fold(word),))
        # as in words(): not the phrases inside examples
        return next((r[1:] for r in rows if r[0].lower() == word and "#" not in r[2]
                     and r[2].count(".") < 3), None)

    @lru_cache(maxsize=5000)
    def explain(self, word):
        """Headwords for a word as it stands in a text; the parts, if it is a compound."""
        return lemma(word, self.headword)

    def article(self, file):
        r = self.db.execute("SELECT title,html,trans FROM art WHERE file=?", (file,)).fetchone()
        if r:
            return r[0], zlib.decompress(r[1]).decode(), json.loads(zlib.decompress(r[2]))


def render(dic, html, trans, langs, show_all, dark):
    """Fill the translation placeholders and add the style sheet."""
    def fill(m):
        t = trans[int(m.group(1))]
        codes = [c for c in langs if c in t]
        if show_all:
            codes += sorted((c for c in t if c not in codes), key=lambda c: dic.langs[c][0])
        items = ['<span class="lng">%s</span> <span class="trd">%s</span>' % (
            dic.lang_name(c), ", ".join(t[c])) for c in codes]
        if not items:
            return ""
        if m.group(2) == "e":
            return '<div class="tre">%s</div>' % " · ".join(items)
        if m.group(2) == "s":
            return " · ".join(items) + "<br>"
        return '<div class="trs">%s</div>' % "<br>".join(items)

    col = dict(link="#7cc4ff", mute=MUTE[dark], trd=TRD[dark], head="#8fd6a0", ekz="#c8ccd0") \
        if dark else dict(link="#0b61a4", mute=MUTE[dark], trd=TRD[dark], head="#14632d",
                          ekz="#3d4247")
    css = """h1{font-size:xx-large;color:%(head)s;margin-bottom:4px}
        h2{font-size:x-large;color:%(head)s;margin-top:18px;margin-bottom:4px}
        a{color:%(link)s;text-decoration:none}
        .snc{margin-top:8px;margin-left:12px} .subsnc{margin-top:4px;margin-left:16px}
        .ekz{margin-left:22px;margin-top:3px;color:%(ekz)s} .rim{margin-top:6px;margin-left:12px}
        .ref{margin-top:3px;margin-left:12px} .lbl,.uzo,.klr,.fnt,.lng{color:%(mute)s}
        .fnt{font-size:small;font-weight:normal} .trs{margin-top:6px;margin-bottom:6px;margin-left:12px}
        .tre{margin-left:14px} .trd{color:%(trd)s;font-weight:600}""" % col
    body = re.sub(r"<!--T(\d+)([es]?)-->", fill, html)
    return "<style>%s</style>%s" % (css, body)


class ArticleView(QTextBrowser):
    """Shows an article with its small images: subjects (vinjetoj) and sources (a book).

    A click on an Esperanto word of the text asks for its meaning."""
    wordClicked = pyqtSignal(str)
    known = staticmethod(lambda word: False)
    pressed = None

    def is_dark(self):
        return self.palette().color(QPalette.Base).lightness() < 128

    def scrolled(self, pos):
        return QPointF(pos) + QPointF(self.horizontalScrollBar().value(),
                                      self.verticalScrollBar().value())

    def word_at(self, pos):
        """The word under the mouse; "" on links, images, headings and translations."""
        doc, at = self.document(), self.scrolled(pos)
        i = doc.documentLayout().hitTest(at, Qt.ExactHit)
        if i < 0 or self.anchorAt(pos) or doc.findBlock(i).blockFormat().headingLevel():
            return ""
        form = doc.documentLayout().formatAt(at).toCharFormat()
        if form.foreground().color() == QColor(TRD[self.is_dark()]):
            return ""

        def inside(k):
            c = doc.characterAt(k)
            return c.isalpha() or c == "-" and doc.characterAt(k - 1).isalpha() \
                and doc.characterAt(k + 1).isalpha()

        if not inside(i):
            return ""
        start = end = i
        while start and inside(start - 1):
            start -= 1
        while inside(end):
            end += 1
        word = "".join(map(doc.characterAt, range(start, end)))
        if doc.characterAt(end) in ("'", "’"):
            word += "'"  # poetic hund' for hundo
        if "-" in word and not self.known(word):
            # neither part of a hyphenated word may get lost: take the one under the mouse
            left = word.rfind("-", 0, i - start) + 1
            right = word.find("-", i - start)
            word = word[left:right if right >= 0 else None]
        return word

    def mousePressEvent(self, e):
        self.pressed = e.pos() if e.button() == Qt.LeftButton and not e.modifiers() else None
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        start, self.pressed = self.pressed, None
        word = ""
        if start is not None and e.button() == Qt.LeftButton and (
                e.pos() - start).manhattanLength() < QApplication.startDragDistance():
            word = self.word_at(e.pos())
        super().mouseReleaseEvent(e)
        if word and not self.textCursor().hasSelection():
            self.wordClicked.emit(word)

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        if not e.buttons() and not self.anchorAt(e.pos()):
            word = self.word_at(e.pos())
            self.viewport().setCursor(Qt.PointingHandCursor if word and self.known(word)
                                      else Qt.IBeamCursor)

    def loadResource(self, kind, url):
        if kind != QTextDocument.ImageResource or url.scheme() != "smb":
            return super().loadResource(kind, url)
        name = os.path.basename(url.path())
        img = QImage(os.path.join(HERE, "smb", name + ".png")).convertToFormat(
            QImage.Format_ARGB32)
        dark = self.is_dark()
        if name == "fnt":
            p = QPainter(img)
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(img.rect(), QColor(MUTE[dark]))
            p.end()
        elif dark:
            img.invertPixels()  # the vignettes are black
        ratio = self.devicePixelRatioF()
        line = QFontMetrics(self.document().defaultFont()).height()
        img = img.scaledToHeight(round(line * (0.8 if name == "fnt" else 1.25) * ratio),
                                 Qt.SmoothTransformation)
        img.setDevicePixelRatio(ratio)
        return img

    def viewportEvent(self, e):
        if e.type() != QEvent.ToolTip:
            return super().viewportEvent(e)
        # Qt's own search takes the character beside the mouse, not the one under it
        tip = self.document().documentLayout().formatAt(self.scrolled(e.pos())).toCharFormat().toolTip()
        if tip:
            QToolTip.showText(e.globalPos(), "<p>%s</p>" % escape(tip), self)
        else:
            QToolTip.hideText()
        return True


class Rows(QAbstractListModel):
    """Search results or the whole word list; texts are made only for visible lines."""
    rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and role in (Qt.DisplayRole, Qt.ToolTipRole):
            word, lng, head = self.rows[index.row()][:3]
            return word if lng == "eo" else "%s  →  %s   [%s]" % (word, head, lng)

    def fill(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class Theme:
    """Switches the application between the system look, light and dark."""
    NAMES = [("system", "Laŭ la sistemo"), ("light", "Hela"), ("dark", "Malhela")]
    #          window     base       text       button     disabled   highlight  link
    COLORS = {"light": ("#f3f4f5", "#ffffff", "#1b1d1f", "#e9ebed", "#9a9fa4", "#1f7a3d", "#0b61a4"),
              "dark": ("#25282b", "#1b1d1f", "#e4e6e8", "#33373b", "#74797e", "#2c8a4b", "#7cc4ff")}

    def __init__(self, app):
        self.app = app
        self.style, self.palette = app.style().objectName(), QPalette(app.palette())

    def apply(self, name):
        if name not in self.COLORS:
            self.app.setStyle(self.style)
            self.app.setPalette(self.palette)
            return
        window, base, text, button, off, high, link = map(QColor, self.COLORS[name])
        p = QPalette(button, window)
        for role, c in ((QPalette.Window, window), (QPalette.Base, base),
                        (QPalette.AlternateBase, window), (QPalette.Button, button),
                        (QPalette.ToolTipBase, base), (QPalette.WindowText, text),
                        (QPalette.Text, text), (QPalette.ButtonText, text),
                        (QPalette.ToolTipText, text), (QPalette.PlaceholderText, off),
                        (QPalette.Highlight, high), (QPalette.HighlightedText, QColor("white")),
                        (QPalette.Link, link)):
            p.setColor(role, c)
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            p.setColor(QPalette.Disabled, role, off)
        self.app.setStyle("Fusion")
        self.app.setPalette(p)
        if name == "dark":
            # Fusion outlines check boxes in near-black: give them a lighter ground
            p.setColor(QPalette.Base, QColor("#43494e"))
            for cls in ("QCheckBox", "QListWidget"):
                self.app.setPalette(p, cls)


DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                    "vortujo")


def open_dictionary():
    """The updated database of the user, unless the one of the program is newer."""
    if os.environ.get("VORTARO_DB"):
        return Dictionary(os.environ["VORTARO_DB"])
    try:
        own = Dictionary(os.path.join(DATA, "revo.db"))
        if own.format != FORMAT:
            own = None
    except (sqlite3.Error, KeyError):         # absent or damaged
        own = None
    try:
        bundled = Dictionary(os.path.join(HERE, "revo.db"))
    except sqlite3.Error:
        if own:
            return own
        raise
    return own if own and own.date >= bundled.date else bundled


class Updater(QObject):
    """Runs update.py; the window owns it, so the settings may be closed meanwhile."""
    changed = pyqtSignal()
    updated = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.text, self.part = "", (0, 0)     # (0, 0): length unknown
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.SeparateChannels)
        self.proc.setStandardErrorFile(QProcess.nullDevice())
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.failed)
        self.result = None

    def running(self):
        return self.proc.state() != QProcess.NotRunning

    def show(self, text, part=(0, 0)):
        self.text, self.part = text, part
        self.changed.emit()

    def start(self, dic):
        n = dic.db.execute("SELECT count(*) FROM art").fetchone()[0]
        self.result = None
        self.proc.start(sys.executable, ["-I", "-B", os.path.join(HERE, "update.py"),
                                         dic.commit, str(n), DATA])
        self.show("Serĉas novajn datumojn…")

    def read(self):
        while self.proc.canReadLine():
            word, _, rest = self.proc.readLine().data().decode().strip().partition(" ")
            if word == "load":
                self.show("Elŝutas: %s MB" % rest)
            elif word == "build":
                n, total = map(int, rest.split())
                self.show("Kreas la vortaron…", (n, total))
            elif word in ("same", "done", "error"):
                self.result = word, rest

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.show("Eraro: la ĝisdatigo ne lanĉiĝis")

    def finished(self):
        self.read()
        word, rest = self.result or ("error", "la ĝisdatigo ĉesis neatendite")
        if word == "done":
            self.show("La datumoj estas ĝisdatigitaj.")
            self.updated.emit()
        else:
            self.show("La datumoj jam estas la plej novaj." if word == "same" else "Eraro: " + rest)

    def stop(self):
        if not self.running():
            return
        pid = self.proc.processId()
        try:
            os.killpg(pid, signal.SIGKILL)    # with its helpers
        except OSError:
            self.proc.kill()                  # it has not made its own group yet
        self.proc.waitForFinished(3000)
        shutil.rmtree(os.path.join(DATA, "tmp"), ignore_errors=True)
        if self.result is None:
            self.show("Nuligita.")


class SettingsDialog(QDialog):
    """Changes apply at once, so the effect is visible behind the dialog."""

    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Agordoj")
        self.theme = QComboBox()
        for code, name in Theme.NAMES:
            self.theme.addItem(name, code)
        self.theme.setCurrentIndex(max(0, self.theme.findData(win.theme_name)))
        self.family = QFontComboBox()
        self.family.setCurrentFont(QFont(win.family) if win.family else QApplication.font())
        self.family.setEnabled(bool(win.family))
        self.system = QCheckBox("Laŭ la sistemo")
        self.system.setChecked(not win.family)
        self.size = QSpinBox()
        self.size.setRange(*win.SIZES)
        self.size.setSuffix(" pt")
        self.size.setValue(win.size)
        form = QFormLayout()
        form.addRow("Etoso:", self.theme)
        form.addRow("Tiparo:", self.system)
        form.addRow("", self.family)
        form.addRow("Grando:", self.size)
        self.all = QCheckBox("Ĉiuj tradukoj")
        self.all.setChecked(win.all)
        self.all.toggled.connect(win.set_all)
        langs = QPushButton("Lingvoj…")
        langs.setAutoDefault(False)
        langs.clicked.connect(lambda: win.pick_languages())
        form.addRow("Tradukoj:", self.all)
        form.addRow("", langs)
        self.win, self.updater = win, win.updater
        self.date = QLabel()
        self.renew = QPushButton()
        self.renew.setAutoDefault(False)
        self.renew.setToolTip("Elŝutas proksimume 40 MB el github.com/revuloj")
        self.renew.clicked.connect(lambda: self.updater.stop() if self.updater.running()
                                    else self.updater.start(win.dic))
        self.bar, self.state = QProgressBar(), QLabel()
        self.state.setWordWrap(True)
        form.addRow("Datumoj:", self.date)
        form.addRow("", self.renew)
        form.addRow("", self.bar)
        form.addRow("", self.state)
        self.updater.changed.connect(self.show_update)
        self.show_update()
        bb = QDialogButtonBox()
        reset = bb.addButton("Defaŭltaj", QDialogButtonBox.ResetRole)
        bb.addButton("Fermi", QDialogButtonBox.RejectRole)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.theme.currentIndexChanged.connect(lambda: win.set_theme(self.theme.currentData()))
        self.system.toggled.connect(self.system_toggled)
        for signal in (self.system.toggled, self.family.currentFontChanged, self.size.valueChanged):
            signal.connect(lambda: win.set_font(self.chosen_family(), self.size.value()))
        reset.clicked.connect(lambda: (self.theme.setCurrentIndex(0), self.size.setValue(win.SIZE),
                                       self.all.setChecked(False),
                                       self.system.setChecked(True)))

    def show_update(self):
        busy = self.updater.running()
        self.date.setText("stato: " + self.win.dic.date)
        self.renew.setText("Nuligi la ĝisdatigon" if busy else "Ĝisdatigi la datumojn")
        self.bar.setVisible(busy)
        self.bar.setRange(0, self.updater.part[1])
        self.bar.setValue(self.updater.part[0])
        self.state.setVisible(bool(self.updater.text))
        self.state.setText(self.updater.text)

    def system_toggled(self, on):
        self.family.setEnabled(not on)
        if on:
            self.family.setCurrentFont(QApplication.font())

    def chosen_family(self):
        return "" if self.system.isChecked() else self.family.currentFont().family()


class LanguageDialog(QDialog):
    def __init__(self, parent, dic, chosen):
        super().__init__(parent)
        self.setWindowTitle("Lingvoj de la tradukoj")
        self.resize(360, 480)
        self.list = QListWidget()
        codes = [c for c in chosen if c in dic.langs]
        codes += sorted((c for c in dic.langs if c not in codes and c != "eo"),
                        key=lambda c: -dic.langs[c][1])
        for c in codes:
            it = QListWidgetItem("%s  (%s)" % (dic.lang_name(c), thousands(dic.langs[c][1])))
            it.setData(Qt.UserRole, c)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c in chosen else Qt.Unchecked)
            self.list.addItem(it)
        self.list.setDragDropMode(QListWidget.InternalMove)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Bone")
        bb.button(QDialogButtonBox.Cancel).setText("Nuligi")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Marku lingvojn; trenu por ordigi (nombro = kvanto de vortoj)"))
        lay.addWidget(self.list)
        lay.addWidget(bb)

    def chosen(self):
        items = [self.list.item(i) for i in range(self.list.count())]
        return [i.data(Qt.UserRole) for i in items if i.checkState() == Qt.Checked]


class Window(QMainWindow):
    SIZES, SIZE = (8, 40), 12

    def __init__(self, dic, settings, theme):
        super().__init__()
        self.theme = theme
        self.theme_name = settings.value("theme", "system")
        theme.apply(self.theme_name)
        self.family = settings.value("family", "")  # empty: follow the system font
        self.size = int(settings.value("font", self.SIZE))
        self.lists = {}
        self.dic, self.set = dic, settings
        self.updater = Updater(self)
        self.updater.updated.connect(self.reload)
        self.langs = json.loads(settings.value("langs", '["th","en"]'))
        self.all = settings.value("all", "0") == "1"
        self.history, self.pos = [], -1
        self.places = {}  # how far each article of the history was scrolled
        self.setWindowTitle("Vortujo")
        self.resize(1000, 680)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Serĉi: hundo, sxipo, สุนัข, dog…")
        self.edit.setClearButtonEnabled(True)
        self.combo = QComboBox()
        self.combo.addItem("Ĉiuj lingvoj", None)
        first = ["eo"] + self.langs
        rest = sorted((c for c in dic.langs if c not in first), key=lambda c: -dic.langs[c][1])
        for c in first + rest:
            if c in dic.langs:
                self.combo.addItem(dic.lang_name(c), c)
        self.model = Rows(self)
        self.results = QListView()
        self.results.setUniformItemSizes(True)
        self.results.setModel(self.model)
        self.letters = QLabel()
        self.letters.setWordWrap(True)
        self.letters.linkActivated.connect(self.jump)
        self.count = QLabel()
        left = QWidget()
        lay = QVBoxLayout(left)
        for w in (self.edit, self.combo, self.letters, self.results, self.count):
            lay.addWidget(w)

        self.view = ArticleView()
        self.view.setOpenLinks(False)
        self.view.document().setDocumentMargin(16)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.view)
        split.setStretchFactor(1, 1)
        split.setSizes([320, 680])
        self.setCentralWidget(split)

        bar = QToolBar("Ilobreto")
        bar.setMovable(False)
        self.addToolBar(bar)
        self.back = self.action(bar, "◀ Reen", "Alt+Left", lambda: self.step(-1))
        self.fwd = self.action(bar, "Antaŭen ▶", "Alt+Right", lambda: self.step(1))
        bar.addSeparator()
        self.action(bar, "▲ Antaŭa", "Ctrl+Up", lambda: self.neighbour(-1))
        self.action(bar, "▼ Sekva", "Ctrl+Down", lambda: self.neighbour(1))
        self.make_menus()
        find = QAction(self)
        find.setShortcuts([QKeySequence("Ctrl+F"), QKeySequence("Ctrl+L")])
        find.triggered.connect(lambda: (self.edit.setFocus(), self.edit.selectAll()))
        self.addAction(find)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.search)
        self.typed, self.converting = "", False
        self.edit.textEdited.connect(self.convert_x)
        self.edit.textChanged.connect(lambda: self.timer.start())
        self.edit.returnPressed.connect(self.enter)
        self.combo.currentIndexChanged.connect(lambda: self.search())
        self.results.selectionModel().currentChanged.connect(self.pick)
        self.results.clicked.connect(self.pick)
        self.view.anchorClicked.connect(self.follow)
        self.view.known = dic.explain
        self.view.wordClicked.connect(self.look_up)
        self.color_letters()
        self.apply_font()
        self.welcome()
        self.update_nav()
        self.search()
        self.edit.setFocus()

    def action(self, bar, text, key, fn):
        a = QAction(text, self)
        if key:
            a.setShortcut(QKeySequence(key))
        a.triggered.connect(lambda: fn())
        bar.addAction(a)
        return a

    def make_menus(self):
        bar = self.menuBar()
        self.action(bar, "&Agordoj", "Ctrl+,", lambda: SettingsDialog(self).exec_())
        self.action(bar, "&Pri", None, self.about)
        for keys, size in ((("Ctrl++", "Ctrl+="), lambda: self.size + 1),
                           (("Ctrl+-",), lambda: self.size - 1),
                           (("Ctrl+0",), lambda: self.SIZE)):
            a = QAction(self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.triggered.connect(lambda _=False, size=size: self.set_font(self.family, size()))
            self.addAction(a)

    def welcome(self):
        n = sum(k for _, k in self.dic.langs.values())
        self.view.setHtml(
            "<h1>Vortujo</h1><p>Senreta vortaro el la datumoj de Reta Vortaro "
            "(stato: %s)</p><p>%s serĉvortoj en %d lingvoj</p>"
            "<ul><li>Tajpu per la x-sistemo: <b>sx</b> tuj fariĝas <b>ŝ</b>; "
            "dua x malfaras tion (<b>sxx</b> = sx)</li>"
            "<li>Serĉu en Esperanto aŭ en iu ajn alia lingvo en la sama kampo</li>"
            "<li>Alklaku ligilon en artikolo por iri al rilata vorto</li>"
            "<li>Alklaku vorton en klarigo aŭ ekzemplo por vidi ĝian signifon</li>"
            "<li>Lasu la serĉkampon malplena por foliumi ĉiujn vortojn de A ĝis Z</li>"
            "<li>Elektu etoson kaj tiparon en <b>Agordoj</b></li></ul>" % (
                self.dic.date, thousands(n), len(self.dic.langs)))

    def convert_x(self, text):
        """Turn cx, gx... into ĉ, ĝ... while typing or pasting; a second x undoes it."""
        if self.converting:
            return
        grown = len(text) - len(self.typed)
        if grown > 0 and self.combo.currentData() in (None, "eo"):
            at = self.edit.cursorPosition()
            start = max(0, at - (2 if grown == 1 else grown))
            old = text[start:at]
            new = x_pair(old) if grown == 1 else from_x(old)
            if new and new != old:
                self.converting = True          # insert() reports an edit as well
                self.edit.setSelection(start, at - start)
                self.edit.insert(new)           # unlike setText(), keeps Ctrl+Z working
                self.converting = False
        self.typed = self.edit.text()

    def search(self):
        self.timer.stop()
        self.typed = self.edit.text()
        q = self.edit.text().strip()
        self.letters.setVisible(not q and self.combo.currentData() in (None, "eo"))
        if not q:
            self.browse(self.combo.currentData() or "eo")
            return
        rows = self.dic.search(q, self.combo.currentData(), self.langs)
        self.model.fill(rows)
        self.results.scrollToTop()
        self.count.setText("Nenio trovita" if not rows else "%d rezulto%s%s" % (
            len(rows), "j" if len(rows) > 1 else "", " (nur la unuaj)" if len(rows) == LIMIT else ""))

    def browse(self, lng):
        """List every word of the language, placed at the article now open."""
        if lng not in self.lists:
            self.lists[lng] = self.dic.words(lng)
        rows = self.lists[lng]
        self.model.fill(rows)
        self.count.setText("%s vortoj" % thousands(len(rows)))
        self.results.scrollToTop()
        if self.pos >= 0:
            here = self.history[self.pos]
            row = next((i for i, r in enumerate(rows) if r[3:5] == here), None)
            if row is None:
                row = next((i for i, r in enumerate(rows) if r[3] == here[0]), None)
            if row is not None:
                self.select(row, show=False)

    def select(self, row, show=True):
        """Make a line current; with show=False the open article stays as it is."""
        index = self.model.index(row)
        self.results.selectionModel().blockSignals(not show)
        self.results.setCurrentIndex(index)
        self.results.selectionModel().blockSignals(False)
        self.results.scrollTo(index, QListView.PositionAtCenter)
        self.results.viewport().update()

    def jump(self, letter):
        key = eo_order(letter)
        row = next((i for i, r in enumerate(self.model.rows) if eo_order(r[0]) >= key), None)
        if row is not None:
            self.results.setCurrentIndex(self.model.index(row))
            self.results.scrollTo(self.model.index(row), QListView.PositionAtTop)

    def neighbour(self, d):
        """Open the previous or next word of the list."""
        now = self.results.currentIndex()
        row = now.row() + d if now.isValid() else 0
        if 0 <= row < len(self.model.rows):
            self.results.setCurrentIndex(self.model.index(row))

    def enter(self):
        self.search()
        if self.model.rows:
            if self.edit.text().strip():
                self.select(0)
            self.results.setFocus()

    def pick(self, index, _prev=None):
        if index.isValid():
            self.open(*self.model.rows[index.row()][3:5])

    def follow(self, url):
        s = url.toString()
        if s.startswith("revo:"):
            target = s[5:]
            if not self.open(target.split(".")[0], target):
                self.statusBar().showMessage("Artikolo ne trovita: " + target, 4000)
        elif s.startswith("http"):
            QDesktopServices.openUrl(url)

    def look_up(self, word):
        """Open the article of a word clicked in the text; offer the parts of a compound."""
        found = self.dic.explain(word)
        if not found:
            self.statusBar().showMessage("Vorto ne trovita: " + word, 4000)
        elif len(found) == 1:
            self.open(*self.dic.headword(found[0]))
        else:
            menu = QMenu(self)
            for w in found:
                menu.addAction(w, lambda _=False, w=w: self.open(*self.dic.headword(w)))
            menu.exec_(QCursor.pos())

    def open(self, file, anchor, record=True):
        art = self.dic.article(file)
        if not art:
            return False
        if record and (self.pos < 0 or self.history[self.pos] != (file, anchor)):
            self.places[self.pos] = self.view.verticalScrollBar().value()
            self.history = self.history[:self.pos + 1] + [(file, anchor)]
            self.pos = len(self.history) - 1
        self.view.setHtml(render(self.dic, art[1], art[2], self.langs, self.all,
                                 self.is_dark()))
        if anchor == file:
            self.view.verticalScrollBar().setValue(0)
        else:
            self.view.scrollToAnchor(anchor)
        self.setWindowTitle("%s – Vortujo" % art[0])
        self.update_nav()
        return True

    def step(self, d):
        if 0 <= self.pos + d < len(self.history):
            self.places[self.pos] = self.view.verticalScrollBar().value()
            self.pos += d
            self.open(*self.history[self.pos], record=False)
            self.view.verticalScrollBar().setValue(self.places[self.pos])

    def update_nav(self):
        self.back.setEnabled(self.pos > 0)
        self.fwd.setEnabled(self.pos < len(self.history) - 1)

    def refresh(self):
        if self.pos >= 0:
            self.open(*self.history[self.pos], record=False)

    def set_all(self, on):
        self.all = on
        self.set.setValue("all", "1" if on else "0")
        self.refresh()

    def pick_languages(self):
        d = LanguageDialog(self, self.dic, self.langs)
        if d.exec_():
            self.langs = d.chosen()
            self.set.setValue("langs", json.dumps(self.langs))
            self.refresh()

    def is_dark(self):
        return QApplication.palette().color(QPalette.Base).lightness() < 128

    def color_letters(self):
        """Rich-text links in a label keep their first colour, so it is written out."""
        link = Theme.COLORS["dark" if self.is_dark() else "light"][-1]
        self.letters.setText(" ".join(
            '<a href="%s" style="color:%s;text-decoration:none">%s</a>' % (c, link, c.upper())
            for c in ALPHABET if c not in "qwxy"))

    def reload(self):
        """Show the updated data at once."""
        self.dic = open_dictionary()
        self.view.known = self.dic.explain
        self.lists = {}
        self.redraw()
        if self.pos < 0:
            self.welcome()
        self.search()
        self.updater.changed.emit()

    def closeEvent(self, e):
        self.updater.stop()
        super().closeEvent(e)

    def set_theme(self, name):
        self.theme_name = name
        self.set.setValue("theme", name)
        self.theme.apply(name)
        self.color_letters()
        self.apply_font()
        self.redraw()

    def redraw(self):
        """Render again at the same place; colours and images depend on theme and font."""
        at = self.view.verticalScrollBar().value()
        self.refresh()
        self.view.verticalScrollBar().setValue(at)

    def set_font(self, family, size):
        self.family = family
        self.size = max(self.SIZES[0], min(self.SIZES[1], size))
        self.set.setValue("family", self.family)
        self.set.setValue("font", self.size)
        self.apply_font()
        self.redraw()

    def apply_font(self):
        """Use the chosen font for the article, the search field and the results."""
        f = QFont(self.family) if self.family else QApplication.font()
        f.setPointSize(self.size)
        for w in (self.view, self.edit, self.results):
            w.setFont(f)
        self.view.document().setDefaultFont(f)

    def about(self):
        QMessageBox.about(self, "Pri Vortujo", (
            "<b>Vortujo</b><p>Senreta vortaro el la datumoj de Reta Vortaro</p><p>Enhavo: Reta Vortaro (<a href='https://reta-vortaro.de'>"
            "reta-vortaro.de</a>) stato: %s, permesilo GPL-2.0</p>"
            "<p>Ĉi tiu programo ne estas oficiala programo de Reta Vortaro.<br>Ĝi uzas PyQt5 (GPL-3.0).</p>") % self.dic.date)


# Prints the font of the desktop, e.g. "Noto Sans 10".
GTK_FONT = """
from ctypes import CDLL, byref, c_char_p, c_void_p
gtk, obj = CDLL("libgtk-3.so.0"), CDLL("libgobject-2.0.so.0")
gtk.gtk_settings_get_default.restype = c_void_p
if gtk.gtk_init_check(None, None):
    name = c_char_p()
    obj.g_object_get(c_void_p(gtk.gtk_settings_get_default()), b"gtk-font-name", byref(name), None)
    print((name.value or b"").decode())
"""


def use_gtk_font(app):
    """The bundled Qt has no GTK plugin and knows only KDE's font; ask GTK for the others.

    GTK runs in a process of its own, because it does not mix well with Qt in one program."""
    if app.font().family() != "Sans Serif":  # Qt's fallback when it found no system font
        return
    try:
        out = subprocess.run([sys.executable, "-I", "-c", GTK_FONT], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=3).stdout.decode()
    except (OSError, subprocess.SubprocessError):
        return
    m = re.match(r"(.+?)[ ,]+(\d+(?:\.\d+)?)$", out.strip())
    if not m:
        return
    # the name may end in a style: "Noto Sans Bold"
    words, known = m.group(1).split(), set(QFontDatabase().families())
    for i in range(len(words), 0, -1):
        family = " ".join(words[:i]).rstrip(",")
        if family in known:
            f = QFont(family)
            f.setPointSizeF(float(m.group(2)))
            if words[i:]:
                f.setStyleName(" ".join(words[i:]))
            app.setFont(f)
            return


def main():
    # set by AppRun for the bundled libraries; must not reach the web browser we may start
    os.environ.pop("LD_LIBRARY_PATH", None)
    app = QApplication(sys.argv)
    use_gtk_font(app)
    eo = Esperanto()
    app.installTranslator(eo)
    app.setApplicationName("vortujo")
    app.setDesktopFileName("vortujo")
    app.setWindowIcon(QIcon(os.path.join(HERE, "vortaro.png")))
    dic = open_dictionary()
    # settings keep the first name of the program, so that nobody loses them
    win = Window(dic, QSettings("vortaro", "vortaro"), Theme(app))
    win.show()
    if len(sys.argv) > 1:
        win.edit.setText(" ".join(sys.argv[1:]))
        win.enter()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Vortujo - offline desktop reader for Reta Vortaro (reta-vortaro.de)."""
import json
import os
import re
import sqlite3
import sys
import zlib

from PyQt5.QtCore import QAbstractListModel, QModelIndex, QSettings, Qt, QTimer, QTranslator, QUrl
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPalette
from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QComboBox, QDialog,
                             QDialogButtonBox, QFontComboBox, QFormLayout, QLabel, QLineEdit,
                             QListView, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                             QSpinBox, QSplitter, QTextBrowser, QToolBar, QVBoxLayout, QWidget)

# python -I leaves the script's own folder out of sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from textkey import ALPHABET, eo_order, fold, from_x, thai_order, to_x, x_pair  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = 300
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
        self.date = self.db.execute("SELECT v FROM meta WHERE k='date'").fetchone()[0]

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

    col = dict(link="#7cc4ff", mute="#9aa0a6", trd="#8fd6a0", head="#8fd6a0", ekz="#c8ccd0") \
        if dark else dict(link="#0b61a4", mute="#6b7075", trd="#1c6b35", head="#14632d",
                          ekz="#3d4247")
    css = """h1{font-size:xx-large;color:%(head)s;margin-bottom:4px}
        h2{font-size:x-large;color:%(head)s;margin-top:18px;margin-bottom:4px}
        a{color:%(link)s;text-decoration:none}
        .snc{margin-top:8px;margin-left:12px} .subsnc{margin-top:4px;margin-left:16px}
        .ekz{margin-left:22px;margin-top:3px;color:%(ekz)s} .rim{margin-top:6px;margin-left:12px}
        .ref{margin-top:3px;margin-left:12px} .lbl,.uzo,.klr,.fnt,.lng{color:%(mute)s}
        .fnt{font-size:small} .trs{margin-top:6px;margin-bottom:6px;margin-left:12px}
        .tre{margin-left:14px} .trd{color:%(trd)s;font-weight:600}""" % col
    body = re.sub(r"<!--T(\d+)([es]?)-->", fill, html)
    return "<style>%s</style>%s" % (css, body)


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
        self.family.setCurrentFont(QFont(win.family))
        self.size = QSpinBox()
        self.size.setRange(*win.SIZES)
        self.size.setSuffix(" pt")
        self.size.setValue(win.size)
        form = QFormLayout()
        form.addRow("Etoso:", self.theme)
        form.addRow("Tiparo:", self.family)
        form.addRow("Grando:", self.size)
        bb = QDialogButtonBox()
        reset = bb.addButton("Defaŭltaj", QDialogButtonBox.ResetRole)
        bb.addButton("Fermi", QDialogButtonBox.RejectRole)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.theme.currentIndexChanged.connect(lambda: win.set_theme(self.theme.currentData()))
        self.family.currentFontChanged.connect(lambda f: win.set_font(f.family(), self.size.value()))
        self.size.valueChanged.connect(lambda n: win.set_font(self.family.currentFont().family(), n))
        reset.clicked.connect(lambda: (self.theme.setCurrentIndex(0), self.size.setValue(12),
                                       self.family.setCurrentFont(QApplication.font())))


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
    SIZES = (8, 40)

    def __init__(self, dic, settings, theme):
        super().__init__()
        self.theme = theme
        self.theme_name = settings.value("theme", "system")
        theme.apply(self.theme_name)
        self.family = settings.value("family", "") or QApplication.font().family()
        self.size = int(settings.value("font", 12))
        self.lists = {}
        self.dic, self.set = dic, settings
        self.langs = json.loads(settings.value("langs", '["th","en"]'))
        self.history, self.pos = [], -1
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

        self.view = QTextBrowser()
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
        for keys, d in ((("Ctrl+-",), -1), (("Ctrl+=", "Ctrl++"), 1)):
            a = QAction(self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.triggered.connect(lambda _=False, d=d: self.set_font(self.family, self.size + d))
            self.addAction(a)
        bar.addSeparator()
        self.action(bar, "Lingvoj…", None, self.pick_languages)
        self.all = QCheckBox("Ĉiuj tradukoj")
        self.all.setChecked(settings.value("all", "0") == "1")
        bar.addWidget(self.all)
        bar.addSeparator()
        self.action(bar, "Agordoj…", "Ctrl+,", lambda: SettingsDialog(self).exec_())
        self.action(bar, "Pri", None, self.about)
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
        self.all.toggled.connect(self.all_toggled)
        self.view.anchorClicked.connect(self.follow)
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

    def welcome(self):
        n = sum(k for _, k in self.dic.langs.values())
        self.view.setHtml(
            "<h1>Vortujo</h1><p>Senreta vortaro el la datumoj de Reta Vortaro "
            "(stato: %s)</p><p>%s serĉvortoj en %d lingvoj</p>"
            "<ul><li>Tajpu per la x-sistemo: <b>sx</b> tuj fariĝas <b>ŝ</b>; "
            "dua x malfaras tion (<b>sxx</b> = sx)</li>"
            "<li>Serĉu en Esperanto aŭ en iu ajn alia lingvo en la sama kampo</li>"
            "<li>Alklaku ligilon en artikolo por iri al rilata vorto</li>"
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

    def open(self, file, anchor, record=True):
        art = self.dic.article(file)
        if not art:
            return False
        if record and (self.pos < 0 or self.history[self.pos] != (file, anchor)):
            self.history = self.history[:self.pos + 1] + [(file, anchor)]
            self.pos = len(self.history) - 1
        self.view.setHtml(render(self.dic, art[1], art[2], self.langs, self.all.isChecked(),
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
            self.pos += d
            self.open(*self.history[self.pos], record=False)

    def update_nav(self):
        self.back.setEnabled(self.pos > 0)
        self.fwd.setEnabled(self.pos < len(self.history) - 1)

    def refresh(self):
        if self.pos >= 0:
            self.open(*self.history[self.pos], record=False)

    def all_toggled(self, on):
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

    def set_theme(self, name):
        self.theme_name = name
        self.set.setValue("theme", name)
        self.theme.apply(name)
        self.color_letters()
        self.apply_font()
        at = self.view.verticalScrollBar().value()
        self.refresh()
        self.view.verticalScrollBar().setValue(at)

    def set_font(self, family, size):
        self.family = family
        self.size = max(self.SIZES[0], min(self.SIZES[1], size))
        self.set.setValue("family", self.family)
        self.set.setValue("font", self.size)
        self.apply_font()

    def apply_font(self):
        """Use the chosen font for the article, the search field and the results."""
        f = QFont(self.family, self.size)
        for w in (self.view, self.edit, self.results):
            w.setFont(f)
        self.view.document().setDefaultFont(f)

    def about(self):
        QMessageBox.about(self, "Pri Vortujo", (
            "<b>Vortujo</b><p>Senreta vortaro el la datumoj de Reta Vortaro</p><p>Enhavo: Reta Vortaro (<a href='https://reta-vortaro.de'>"
            "reta-vortaro.de</a>) stato: %s, permesilo GPL-2.0</p>"
            "<p>Ĉi tiu programo ne estas oficiala programo de Reta Vortaro.<br>Ĝi uzas PyQt5 (GPL-3.0).</p>") % self.dic.date)


def main():
    # set by AppRun for the bundled libraries; must not reach the web browser we may start
    os.environ.pop("LD_LIBRARY_PATH", None)
    app = QApplication(sys.argv)
    eo = Esperanto()
    app.installTranslator(eo)
    app.setApplicationName("vortujo")
    app.setDesktopFileName("vortujo")
    app.setWindowIcon(QIcon(os.path.join(HERE, "vortaro.png")))
    dic = Dictionary(os.environ.get("VORTARO_DB") or os.path.join(HERE, "revo.db"))
    # settings keep the first name of the program, so that nobody loses them
    win = Window(dic, QSettings("vortaro", "vortaro"), Theme(app))
    win.show()
    if len(sys.argv) > 1:
        win.edit.setText(" ".join(sys.argv[1:]))
        win.enter()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

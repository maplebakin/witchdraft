"""Project manager entry point for importing a local manuscript."""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QTabWidget, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from witchdraft.services.manuscript import combine, parse, suggest, write_project


class Review(QDialog):
    def __init__(self, parent, draft, terms):
        super().__init__(parent)
        self.setWindowTitle("Import manuscript")
        self.resize(800, 630)
        self.terms = terms
        self.draft = draft
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("New project name"))
        self.name = QLineEdit(draft.title)
        layout.addWidget(self.name)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        chapters = QListWidget()
        for i, chapter in enumerate(draft.chapters, 1):
            chapters.addItem(f"{i:02}    {chapter.title}    ·    {len(chapter.text.split())} words")
        tabs.addTab(chapters, f"Chapters ({len(draft.chapters)})")
        page = QVBoxLayout()
        review = QWidget()
        review.setLayout(page)
        tabs.addTab(review, f"Connections ({len(terms)})")
        hint = QLabel("Select terms to map. A mention does not prove someone is present. "
                      "Use the same display name and type to merge aliases. "
                      "Click a term to see evidence and shared chapters.")
        hint.setWordWrap(True)
        page.addWidget(hint)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a suggested term")
        page.addWidget(self.filter)
        table = self.table = QTableWidget(len(terms), 4)
        table.setHorizontalHeaderLabels(["Include term", "Map as", "Display name", "Chapters"])
        table.setColumnWidth(0, 180)
        table.setColumnWidth(1, 140)
        table.setColumnWidth(2, 220)
        for row, term in enumerate(terms):
            name = QTableWidgetItem(term.name)
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            name.setCheckState(Qt.CheckState.Unchecked)
            table.setItem(row, 0, name)
            kind = QComboBox()
            kind.addItems(["Character", "Thread"])
            kind.setCurrentIndex(int(term.kind != "PERSON"))
            table.setCellWidget(row, 1, kind)
            table.setItem(row, 2, QTableWidgetItem(term.name))
            count = QTableWidgetItem(str(len(term.hits)))
            count.setFlags(count.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 3, count)
        page.addWidget(table)
        controls = QHBoxLayout()
        quick = QPushButton("Include top 5 of each")
        quick.clicked.connect(self.shortlist)
        controls.addWidget(quick)
        for label, state in (("Include visible", True), ("Clear visible", False)):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, value=state: self.toggle(value))
            controls.addWidget(btn)
        page.addLayout(controls)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(135)
        page.addWidget(self.detail)
        self.filter.textChanged.connect(self.search)
        table.currentCellChanged.connect(self.show_evidence)
        table.itemChanged.connect(self.update_count)
        if terms:
            table.setCurrentCell(0, 0)
        self.status = QLabel()
        layout.addWidget(self.status)
        self.update_count()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Create project")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if terms:
            tabs.setCurrentIndex(1)

    def update_count(self):
        n = len(self.selected())
        self.status.setText(f"{n} terms selected" if n else "No terms selected · chapters only")

    def search(self, query):
        for i, term in enumerate(self.terms):
            self.table.setRowHidden(i, query.casefold() not in term.name.casefold())

    def shortlist(self):
        counts = {"PERSON": 0, "MOTIF": 0}
        for i, term in enumerate(self.terms):
            if counts[term.kind] < 5 and not self.table.isRowHidden(i):
                self.table.item(i, 0).setCheckState(Qt.CheckState.Checked)
                counts[term.kind] += 1

    def toggle(self, include):
        self.table.blockSignals(True)
        for i in range(len(self.terms)):
            if not self.table.isRowHidden(i):
                self.table.item(i, 0).setCheckState(
                    Qt.CheckState.Checked if include else Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self.update_count()

    def show_evidence(self, i):
        if i < 0:
            return
        term = self.terms[i]
        overlaps = [(len(term.hits.keys() & t.hits.keys()), t.name)
                    for t in self.terms if t is not term]
        related = ", ".join(f"{name} ({n})" for n, name in sorted(overlaps, reverse=True)[:8] if n)
        indices = ", ".join(str(j + 1) for j in term.hits)
        self.detail.setPlainText(f"Shared chapters: {related or 'None'}\n{term.example.strip()}\nChapters: {indices}")

    def selected(self):
        return [(term, "PERSON" if self.table.cellWidget(i, 1).currentIndex() == 0 else "MOTIF",
                 self.table.item(i, 2).text())
                for i, term in enumerate(self.terms)
                if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]


def import_manuscript(parent, projects: Path, create_project):
    path, _ = QFileDialog.getOpenFileName(parent, "Import manuscript", "",
                                          "Manuscripts (*.md *.markdown *.txt)")
    if not path:
        return None
    try:
        src = Path(path)
        draft = parse(src.read_bytes(), src.stem)
        dialog = Review(parent, draft, suggest(draft))
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, "Cannot read manuscript", str(exc))
        return None
    while dialog.exec() == QDialog.DialogCode.Accepted:
        try:
            return write_project(projects, dialog.name.text(), draft, combine(dialog.selected()), create_project)
        except Exception as exc:
            QMessageBox.warning(parent, "Cannot create project", str(exc))
    return None

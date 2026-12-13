import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from witchdraft.services.manuscript import combine, parse, suggest, write_project
from witchdraft.services.project_service import ProjectService


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.service = ProjectService({}, 250)
        self.source = (
            "# Lake\n\n## Chapter One\n### Shore\nI met Ada and Addie by the boat.\n"
            "## Chapter Two\n### Shore\nI saw Ada and Addie with a boat.\n"
        ).encode()
        self.draft = parse(self.source, "draft")

    def create(self, path, name):
        return self.service.create_project(path, name, line_height_percent={})

    def test_project(self):
        terms = suggest(self.draft)
        rows = [(t, t.kind, "Ada" if t.kind == "PERSON" else t.name) for t in terms]
        path = write_project(self.parent, "Lake", self.draft, combine(rows), self.create)
        self.assertEqual((path / "original.txt").read_bytes(), self.source)
        files, _ = self.service.load_chapters(path / "vault.db", path / "chapters", len)
        self.assertEqual(len(files), 2)
        self.assertEqual("".join(f.read_text() for _, _, f in files), self.source.decode())
        with sqlite3.connect(path / "vault.db") as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT name FROM characters").fetchall(), [("Ada",)])
            self.assertEqual(db.execute("SELECT count(*) FROM chapter_storylines").fetchone(), (2,))
            self.assertEqual(db.execute(
                "SELECT s.position,e.count FROM scenes s JOIN scene_entities e ON s.id=e.scene_id "
                "JOIN entities t ON t.id=e.entity_id WHERE t.name='Ada' ORDER BY s.position"
            ).fetchall(), [(3, 2), (5, 2)])
        with self.assertRaises(FileExistsError):
            write_project(self.parent, "Lake", self.draft, [], self.create)

    def test_formats(self):
        self.assertEqual(len(parse(b"Chapter 1\r\nHi\r\nChapter 2\r\nBye", "x").chapters), 2)
        self.assertEqual(len(parse(b"# A\nHello\n# B\nBye", "x").chapters), 2)
        self.assertEqual(len(parse(b"Just prose", "x").chapters), 1)
        self.assertEqual(len(parse(b"Chapter I\n~~~\nChapter II\n~~~", "x").chapters), 1)
        for data in [b" ", b"\0", b"\xff"]:
            with self.assertRaises(ValueError):
                parse(data, "x")

    def test_cancel_on_failure(self):
        def fail(path, name):
            self.create(path, name)
            raise OSError("disk full")
        with self.assertRaises(OSError):
            write_project(self.parent, "x", self.draft, [], fail)
        self.assertEqual(list(self.parent.iterdir()), [])

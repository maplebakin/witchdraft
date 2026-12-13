"""Local manuscript analysis. Names and subjects are suggestions, never canon."""
from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from witchdraft.core.io_utils import slugify
from witchdraft.core.scene_utils import split_scenes
from witchdraft.db.schema import utc_timestamp


@dataclass
class Chapter:
    title: str
    text: str


@dataclass
class Candidate:
    name: str
    kind: str
    hits: dict[int, int]  # zero-based chapter index -> mentions
    example: str
    aliases: tuple[str, ...] = ()


@dataclass
class Draft:
    title: str
    source: bytes
    chapters: list[Chapter]


def parse(source: bytes, fallback: str) -> Draft:
    text = source.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip() or "\0" in text:
        raise ValueError("Choose a non-empty UTF-8 Markdown or text manuscript.")
    headings = []
    fence = ""
    for match in re.finditer(r"(?m)^.*$", text):
        line = match.group().strip()
        code = re.match(r"(`{3,}|~{3,})", line)
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
            continue
        if code:
            fence = code[1]
            continue
        md = re.match(r"^(#{1,6})\s+(.+)", line)
        level, label = (len(md[1]), md[2].strip()) if md else (0, line)
        if md or re.match(r"(?i)^chapter\s+(?:\d+|[ivxlcdm]+|[a-z-]+)(?:\s*[:.—–-].*)?$", label):
            headings.append((match.start(), level, label))
    explicit = [h for h in headings if re.match(r"(?i)^chapter\s+\S", h[2])]
    if explicit:
        boundaries = explicit
    elif headings:
        levels = Counter(h[1] for h in headings)
        level = next((k for k in sorted(levels) if levels[k] > 1), min(levels))
        boundaries = [h for h in headings if h[1] == level]
    else:
        boundaries = []
    title = fallback
    if headings and headings[0][1] == 1 and headings[0] not in boundaries[:1]:
        title = headings[0][2]
    if not boundaries:
        return Draft(title, source, [Chapter(fallback, text)])
    chapters = []
    for j, (start, level, label) in enumerate(boundaries):
        end = boundaries[j+1][0] if j+1 < len(boundaries) else len(text)
        subtitle = re.match(r"[^\n]*\n\s*(#{1,6})\s+([^\n]+)", text[start:end])
        if subtitle and len(subtitle[1]) > level and re.match(r"(?i)^chapter\s", label):
            label += " — " + subtitle[2].strip()
        # Keep title matter in the first file so export retains every line.
        chapters.append(Chapter(label, text[start if j else 0:end]))
    return Draft(title, source, chapters)


WORD = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*", re.UNICODE)
DETERMINERS = set("the a an his her their our my your its this that another".split())
COMMON = set("""and for but not how when are was were you they she him them from with
into back what who why yes well here there then now all that this have had has been
would could should did out any one two some other only next first last good few
more every very new same little long time day moment thing way head hand hands
eyes room door table morning evening afternoon night while minutes following
week years something nothing about over under after before said asked looked
turned slowly quietly chapter just down again right still even much going where
which really don't didn't wasn't it's that's please doctor perhaps okay small large enormous second third unusual original adult fucking evolutionary""".split()) | DETERMINERS


def tokens(text):
    for m in WORD.finditer(text):
        yield m, re.sub(r"['’]s$", "", m[0])


def suggest(draft: Draft) -> list[Candidate]:
    counts = defaultdict(Counter)
    names, objects, forms = Counter(), Counter(), {}
    examples = {}
    for j, chapter in enumerate(draft.chapters):
        previous = ""
        for m, word in tokens(chapter.text):
            key = word.casefold()
            if len(key) >= 3 and key not in COMMON:
                counts[key][j] += 1
                if word.istitle() and previous and re.search(r"[\w,]\s+$", chapter.text[max(0,m.start()-6):m.start()]):
                    names[key] += 1
                    forms[key] = word
                if word.islower() and previous in DETERMINERS:
                    objects[key] += 1
                if key not in examples:
                    examples[key] = chapter.text[max(0,m.start()-48):m.end()+74].strip()
            previous = key
    # Singular/plural pairs catch recurring subjects without a preceding article.
    for key, chapters in counts.items():
        plural = key + "s"
        if plural in counts and len(key) >= 4 and names[key] * 2 < sum(chapters.values()) and names[plural] * 2 < sum(counts[plural].values()):
            frequency = min(sum(chapters.values()), sum(counts[plural].values()))
            if frequency >= 3:
                objects[key] += frequency
                objects[plural] += frequency
    result = []
    for person, scores, limit in [(True, names, 35), (False, objects, 150)]:
        group = []
        for key, score in scores.items():
            hits = counts[key]
            if score < 2 or len(hits) < min(2, len(draft.chapters)):
                continue
            if person != (names[key] > objects[key]):
                continue
            group.append(Candidate(forms[key] if person else key,
                                   "PERSON" if person else "MOTIF", dict(hits), examples[key]))
        group.sort(key=lambda c: (-scores[c.name.casefold()], c.name))
        result.extend(group[:limit])
    return result


def combine(rows: list[tuple[Candidate, str, str]]) -> list[Candidate]:
    """Same display name merges selected terms, retaining both spellings."""
    groups = {}
    for candidate, kind, label in rows:
        label = label.strip()
        if not label:
            raise ValueError("Each selected term needs a display name.")
        item = groups.setdefault(label.casefold(), Candidate(label, kind, {}, candidate.example))
        if item.kind != kind:
            raise ValueError(f"Choose the same type for all spellings of {label}.")
        item.aliases += (candidate.name,)
        for i, count in candidate.hits.items():
            item.hits[i] = item.hits.get(i, 0) + count
    return list(groups.values())


def write_project(parent: Path, name: str, draft: Draft, selected: list[Candidate], create_project) -> Path:
    if not name.strip():
        raise ValueError("Enter a project name.")
    dest = parent / slugify(name.strip(), fallback="manuscript")
    parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError("A project with that folder name already exists. Choose a new name.")
    with TemporaryDirectory(dir=parent) as tmp:
        root = Path(tmp) / "book"
        create_project(root, name.strip())
        (root / "original.txt").write_bytes(draft.source)
        db = sqlite3.connect(root / "vault.db")
        try:
            with db:
                _populate(db, root / "chapters", draft, selected)
        finally:
            db.close()
        if dest.exists():
            raise FileExistsError(dest)
        root.rename(dest)
    return dest


def _populate(db, folder, draft, selected):
    db.execute("PRAGMA foreign_keys=ON")
    q = db.execute
    for (filename,) in q("SELECT filename FROM chapters"):
        (folder / filename).unlink(missing_ok=True)
    q("DELETE FROM chapters")
    now = utc_timestamp()
    links = {}
    for item in selected:
        entity = q("INSERT INTO entities(name,type,last_seen) VALUES(?,?,?)",
                   (item.name, item.kind, now)).lastrowid
        person = item.kind == "PERSON"
        sql = ("INSERT INTO characters(name) VALUES(?)" if person else
               "INSERT INTO storylines(name,created_at) VALUES(?,?)")
        ref = q(sql, (item.name,) if person else (item.name, now)).lastrowid
        for term in item.aliases or (item.name,):
            if term.casefold() in links:
                raise ValueError(f"Duplicate search term: {term}")
            links[term.casefold()] = (entity, person, ref)
    position = 0
    for i, chapter in enumerate(draft.chapters, 1):
        filename = f"{i:04}-{slugify(chapter.title, fallback='chapter')[:64]}.md"
        (folder / filename).write_text(chapter.text, encoding="utf-8", newline="")
        cid = q("INSERT INTO chapters(title,filename,position,updated_at) VALUES(?,?,?,?)",
                (chapter.title, filename, i, now)).lastrowid
        for title, body in split_scenes(chapter.text):
            position += 1
            sid = q("INSERT INTO scenes(title,position,updated_at) VALUES(?,?,?)",
                    (title, position, now)).lastrowid
            source = (title if title != "Untitled Scene" else "") + "\n" + body
            counts = Counter(links[w.casefold()] for _, w in tokens(source) if w.casefold() in links)
            for (eid, person, ref), count in counts.items():
                q("INSERT INTO scene_entities(scene_id,entity_id,count) VALUES(?,?,?)", (sid,eid,count))
                if person:
                    q("INSERT INTO scene_characters(scene_id,character_id) VALUES(?,?)", (sid,ref))
                else:
                    q("INSERT OR IGNORE INTO chapter_storylines(chapter_id,storyline_id) VALUES(?,?)", (cid,ref))

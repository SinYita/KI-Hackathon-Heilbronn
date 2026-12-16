"""Infer scheduling evidence from the reference workbook, never from the proposed assignment."""
from __future__ import annotations

from contextvars import ContextVar
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import sqlite3
import os
from contextlib import closing
from pathlib import Path
import json
import re
from deputat_preview import WorkbookPreview

ROOT = Path(__file__).resolve().parent.parent
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
LANGUAGES = {"German": r"deutsch|\bgerman\b", "English": r"englisch|\benglish\b",
             "French": r"französisch|\bfrench\b", "Spanish": r"spanisch|\bspanish\b"}


def requirement(title: str) -> tuple[str, str]:
    languages = [name for name, pattern in LANGUAGES.items() if re.search(pattern, title, re.I)]
    levels = re.findall(r"(?<![a-z0-9])([abc][12])(?![a-z0-9])", title.upper(), re.I)
    return (languages[0] if len(languages) == 1 else "",
            max(levels, key=LEVELS.index, default=""))


@lru_cache(maxsize=1)
def workbook_profiles() -> dict:
    graph = json.loads((ROOT / "knowledge/graph.json").read_text())
    result = {t["id"]: {"name": f"{t['firstName']} {t['lastName']}", "languages": {}} for t in graph["teachers"]}
    version = sha256((ROOT / "deputat.xlsx").read_bytes()).hexdigest()
    with (ROOT / "deputat.xlsx").open("rb") as source:
        for sheet in WorkbookPreview(False).read(source):
            number = re.fullmatch(r"Planung\s*(\d+)", sheet["sheet"], re.I)
            if not number or f"t{number[1]}" not in result:
                continue
            languages = result[f"t{number[1]}"]["languages"]
            for row in sheet["courses"]:
                if not any(value and value > 0 for value in row["ue"]):
                    continue
                language, level = requirement(row["title"])
                if not language or not level:
                    continue
                if language not in languages or LEVELS.index(level) > LEVELS.index(languages[language]["level"]):
                    languages[language] = {"teacher": f"t{number[1]}", "language": language, "kind": "workbook", "version": version, "level": level, "source": f"{sheet['sheet']}!A{row['row']}", "course": row["title"]}
    return result


active_profiles: ContextVar[dict | None] = ContextVar("active_profiles", default=None)


def profiles() -> dict:
    directory = active_profiles.get()
    return workbook_profiles() if directory is None else directory


def directory_with_evidence(db: sqlite3.Connection) -> dict:
    directory = deepcopy(workbook_profiles())
    for (payload,) in db.execute("SELECT payload FROM qualification_records ORDER BY rowid"):
        record = json.loads(payload)
        profile = directory.setdefault(record["teacher"], {"name": record["teacher"], "languages": {}})
        profile.setdefault("records", []).append(record)
        existing = profile["languages"].get(record["language"])
        if not existing or LEVELS.index(existing["level"]) < LEVELS.index(record["level"]):
            profile["languages"][record["language"]] = record
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='teaching_limits'").fetchone():
        for teacher, language, level in db.execute("SELECT teacher, language, level FROM teaching_limits"):
            profile = directory.setdefault(teacher, {"name": teacher, "languages": {}})
            profile.setdefault("limits", {})[language] = level
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='teacher_details'").fetchone():
        for key, payload in db.execute('SELECT id,payload FROM teacher_details'):
            details = json.loads(payload)
            profile = directory.setdefault(key, {"languages": {}})
            profile.update(details=details, aliases=details.get('aliases',[]),
                           name=details['firstName']+' '+details['lastName'])
    return directory


def teacher_key(teacher: str) -> str:
    alias = re.fullmatch(r"(?:planung\s*|teacher\s*|t)(\d+)", teacher.strip(), re.I)
    identity = f"t{alias[1]}" if alias else teacher.strip().casefold()
    return next((key for key, p in profiles().items() if identity in (key, p["name"].casefold(), *p.get("aliases",[]))), identity)

def qualification_issue(teacher: str, title: str) -> str:
    profile = profiles().get(teacher_key(teacher))
    language, level = requirement(title)
    if not profile:
        return f"Qualification unknown: {teacher or 'unassigned teacher'} has no reference profile."
    if not language or not level:
        return "Qualification unknown: course language or CEFR level needs confirmation."
    limits = profile.get("limits", {})
    if language in limits and (not limits[language] or LEVELS.index(level) > LEVELS.index(limits[language])):
        return f"Teaching limit: {teacher} is not available for {language} {level}."
    evidence = profile["languages"].get(language)
    if not evidence or LEVELS.index(evidence["level"]) < LEVELS.index(level):
        return f"Qualification not evidenced: {teacher} needs {language} {level}."
    return ""

def checked_evidence(teacher: str, title: str) -> dict:
    issue = qualification_issue(teacher, title)
    if issue:
        raise ValueError(issue)
    language, _ = requirement(title)
    return profiles()[teacher_key(teacher)]["languages"][language]


if __name__ == "__main__":
    database = Path(os.environ.get("PLANBAR_SCHEDULE_DB", ROOT / ".planbar-schedule.sqlite3"))
    result = workbook_profiles()
    if database.exists():
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='qualification_records'").fetchone():
                result = directory_with_evidence(db)
    print(json.dumps(result, ensure_ascii=False))

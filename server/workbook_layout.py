"""Map workbook columns using aliases or an optional header-only model."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
from pathlib import Path
import subprocess
import time

ALIASES = {
    'title': {'kurstitel', 'kursname', 'kurs', 'titel', 'veranstaltung', 'course', 'course name',
              'course title'},
    'period': {'kursdauer', 'kurszeitraum', 'zeitraum', 'period', 'date range'},
    'start': {'start', 'beginn', 'startdatum', 'von', 'start date'},
    'end': {'end', 'ende', 'enddatum', 'bis', 'end date'},
    'weekdays': {'wochentag', 'wochentage', 'kurstage', 'weekday', 'weekdays'},
    'time': {'uhrzeit', 'unterrichtszeit', 'time', 'time slot'},
    'units': {'ue pro termin', 'ue je termin', 'ue je einheit', 'ue/session', 'units per session'},
    'skill': {'niveau', 'level', 'qualifikation', 'required skill'},
    'teacher': {'teacher', 'instructor', 'assigned teacher', 'lehrkraft', 'dozent', 'dozentin', 'kursleitung'},
    'room': {'room', 'classroom', 'raum', 'kursraum', 'unterrichtsraum'},
    'size': {'teilnehmerzahl', 'teilnehmende', 'participants', 'class size'},
}
YEAR_COLUMNS = re.compile(r'(?<!\d)(20\d{2})(?!\d)')
UE_LABEL = re.compile(r'\b(?:ue|unterrichtseinheiten|teaching units)\b', re.I)


def normalize(label: object) -> str:
    return ' '.join(str(label or '').casefold().strip().replace('_', ' ').split())


@dataclass(frozen=True)
class Layout:
    row: int
    fields: dict[str, int]
    years: dict[int, int]
    method: str

    @property
    def usable(self) -> bool:
        return ('title' in self.fields and
                ('period' in self.fields or {'start', 'end'} <= self.fields.keys()) and bool(self.years))


class LayoutDetector:
    def __init__(self, allow_ai: bool = False) -> None:
        self.allow_ai = allow_ai
        self.ai_deadline = time.monotonic() + 84

    def detect(self, rows: list[tuple[object, ...]]) -> Layout | None:
        candidates: list[tuple[int, dict[int, str], Layout]] = []
        for number, row in enumerate(rows, 1):
            headers = {i: normalize(value) for i, value in enumerate(row) if isinstance(value, str)}
            fields: dict[str, int] = {}
            years: dict[int, int] = {}
            duplicate = False
            for index, label in headers.items():
                for field, aliases in ALIASES.items():
                    if label in aliases:
                        duplicate |= field in fields
                        fields[field] = index
                year = YEAR_COLUMNS.search(label)
                if year and (UE_LABEL.search(label) or label == year[0]):
                    duplicate |= int(year[0]) in years
                    years[int(year[0])] = index
            layout = Layout(number, fields, years, 'headers')
            if duplicate and layout.usable:
                continue
            if layout.usable:
                return layout
            if years and {'title', 'period', 'start', 'end'} & fields.keys():
                candidates.append((len(fields) + len(years), headers, layout))
        if self.allow_ai and candidates:
            _, headers, layout = max(candidates, key=lambda item: item[0])
            return self._map_with_model(headers, layout)
        return None

    def _map_with_model(self, headers: dict[int, str], layout: Layout) -> Layout | None:
        if os.getenv('PLANBAR_AI_PROVIDER') != 'codex':
            return None
        budget = self.ai_deadline - time.monotonic()
        if budget < 4:
            return None
        context = {
            'labels': {i: label for i, label in headers.items() if 0 < len(label) <= 64},
            'knownFields': layout.fields,
            'yearColumns': layout.years,
            'allowedFields': [field for field in ALIASES if field not in layout.fields],
        }
        try:
            worker = subprocess.run(
                [os.getenv('PLANBAR_NODE_PATH', 'node'), str(Path(__file__).with_name('map-workbook-headers.js'))],
                input=json.dumps(context, ensure_ascii=False), capture_output=True, text=True,
                timeout=budget, check=True,
            )
            mappings = json.loads(worker.stdout)['mappings']
            answer = {item['field']: item['column'] for item in mappings}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return None
        if not isinstance(answer, dict):
            return None
        fields = layout.fields.copy()
        occupied = set(fields.values()) | set(layout.years.values())
        for field, index in answer.items():
            if (field in ALIASES and field not in fields and type(index) is int and
                    index in headers and index not in occupied):
                fields[field] = index
                occupied.add(index)
        mapped = Layout(layout.row, fields, layout.years, 'ai')
        return mapped if mapped.usable else None

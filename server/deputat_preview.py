"""Read a teaching workload workbook into a reviewable schedule preview."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from io import BytesIO
import json
import re
import sys
from typing import BinaryIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.workbook.workbook import Workbook

from workbook_layout import LayoutDetector


class WorkbookError(ValueError):
    """The input cannot be reviewed as a teaching workload workbook."""


@dataclass(frozen=True)
class Course:
    sheet: str
    row: int
    title: str
    period: str
    ue: tuple[int | float | None, ...]
    years: tuple[int, ...]
    weekday_text: str = ''

    def preview(self) -> dict[str, object]:
        issues: list[str] = []
        dates: list[str] = []
        period = re.match(
            r'^\s*(\d{1,2}\.)(\d{1,2}\.)?(\d{4})?\s*-\s*(\d{1,2}\.)(\d{1,2}\.)(\d{4})',
            self.period,
        )
        aliases = (
            ('mo', 'mon', 'monday', 'montag'), ('di', 'tue', 'tuesday', 'dienstag'),
            ('mi', 'wed', 'wednesday', 'mittwoch'), ('do', 'thu', 'thursday', 'donnerstag'),
            ('fr', 'fri', 'friday', 'freitag'), ('sa', 'sat', 'saturday', 'samstag'),
            ('so', 'sun', 'sunday', 'sonntag'),
        )
        day_lookup = {name: day for day, names in enumerate(aliases) for name in names}
        candidates = [self.weekday_text] if self.weekday_text else re.findall(r'\(([^()]*)\)', self.title)
        weekdays: set[int] = set()
        for candidate in candidates:
            tokens = re.split(r'[/,;\s]+', candidate.casefold().strip())
            if tokens and all(token in day_lookup for token in tokens):
                weekdays = {day_lookup[token] for token in tokens}
                break
        if not weekdays:
            issues.append('Teaching weekdays are missing or could not be read.')
        if not re.search(r'\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}', self.period):
            issues.append('A clear teaching time is missing.')
        if any(value is None for value in self.ue):
            issues.append('An annual UE value is missing.')
        if period:
            day, month, year, end_day, end_month, end_year = period.groups()
            try:
                start = date(int(year or end_year), int((month or end_month)[:-1]), int(day[:-1]))
                end = date(int(end_year), int(end_month[:-1]), int(end_day[:-1]))
                if not 0 <= (end - start).days <= 730:
                    raise ValueError('invalid period')
                if (end - start).days > 366:
                    issues.append('The course date range exceeds one year.')
                if any(value and not start.year <= expected <= end.year
                       for expected, value in zip(self.years, self.ue)):
                    issues.append('The workbook assigns UE to a year outside the course dates.')
                if start == end and not weekdays:
                    dates = [start.isoformat()]
                elif weekdays:
                    dates = [
                        current.isoformat()
                        for offset in range((end - start).days + 1)
                        if (current := start + timedelta(days=offset)).weekday() in weekdays
                    ]
            except ValueError:
                issues.append('The date range is invalid or exceeds two years.')
        else:
            issues.append('The start or end date is missing or could not be read.')
        return dict(sheet=self.sheet, row=self.row, title=self.title, period=self.period,
                    ue=self.ue, years=self.years, dates=dates, issues=issues)


class WorkbookPreview:
    def __init__(self, allow_ai: bool = False) -> None:
        self.detector = LayoutDetector(allow_ai)

    def read(self, stream: BinaryIO) -> list[dict[str, object]]:
        try:
            with ZipFile(stream) as archive:
                entries = archive.infolist()
                if len(entries) > 300 or sum(entry.file_size for entry in entries) > 8_000_000:
                    raise WorkbookError('The workbook is too large to review.')
            stream.seek(0)
            formulas = load_workbook(stream, read_only=True, keep_links=False)
            try:
                stream.seek(0)
                cached = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
                try:
                    return self._collect(formulas, cached)
                finally:
                    cached.close()
            finally:
                formulas.close()
        except (BadZipFile, ParseError, KeyError, OSError) as exc:
            raise WorkbookError('The file could not be read as an Excel workbook. Choose a valid .xlsx file.') from exc

    def _collect(self, formulas: Workbook, cached: Workbook) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        skipped: list[str] = []
        for name in formulas.sheetnames:
            sheet = formulas[name]
            if (sheet.max_row or 0) > 2000 or (sheet.max_column or 0) > 64:
                raise WorkbookError(f'Worksheet {name} exceeds the review size limit.')
            layout = self.detector.detect(list(sheet.iter_rows(max_row=25, max_col=64, values_only=True)))
            if layout is None:
                skipped.append(name)
                continue
            years = tuple(sorted(layout.years))
            max_col = max(*layout.fields.values(), *layout.years.values()) + 1
            courses: list[dict[str, object]] = []
            totals = [0.0] * len(years)
            summaries: list[dict[str, object]] = []
            for row, (raw, values) in enumerate(zip(
                sheet.iter_rows(min_row=layout.row + 1, max_col=max_col, values_only=True),
                cached[name].iter_rows(min_row=layout.row + 1, max_col=max_col, values_only=True),
            ), layout.row + 1):
                entry = {field: values[col] for field, col in layout.fields.items()}
                title = entry.get('title')
                period = self.period(entry)
                original = tuple(raw[layout.years[year]] for year in years)
                amounts = tuple(values[layout.years[year]] for year in years)
                label = next((cell.strip() for cell in (title, entry.get('period'), entry.get('start')) if isinstance(cell, str) and
                              self.summary_type(cell)), None)
                if label:
                    summaries.append(dict(row=row, label=label, kind=self.summary_type(label), formulas=original, values=amounts))
                    continue
                if isinstance(title, str) and title.strip():
                    teacher = str(entry.get('teacher') or '').strip()
                    numbered_sheet = re.fullmatch(r'Planung\s*([1-9]\d?)', name, re.IGNORECASE)
                    if not teacher and numbered_sheet:
                        teacher = 'Planung ' + numbered_sheet[1]
                    ue = tuple(value if type(value) in (int, float) else None for value in amounts)
                    preview = Course(name, row, title, period, ue, years,
                                     str(entry.get('weekdays') or '')).preview()
                    preview.update(cells=original, suggestions={key: entry[key] for key in ('units', 'skill', 'size')
                                                               if entry.get(key) is not None})
                    preview.update(teacher=teacher, room=str(entry.get('room') or '').strip())
                    courses.append(preview)
                    for index, value in enumerate(ue):
                        totals[index] += value or 0
                elif any(value is not None for value in amounts) or any(raw[layout.years[year]] is not None for year in years):
                    raise WorkbookError(f'Worksheet {name}, row {row}, has annual UE but no recognizable course or summary label. Check the course name and column headings.')
            if not courses:
                skipped.append(name)
                continue
            issues = self.issues(summaries, totals, years)
            result.append(dict(sheet=name, courses=courses, totals=totals, summaries=summaries,
                               issues=issues, years=years, header_row=layout.row, mapping=layout.method))
        if not result:
            raise WorkbookError('Could not find course, date range (or start and end date), and annual UE columns. Check the first 25 rows or try AI for unfamiliar column names.')
        if skipped:
            result[0]['unmapped_sheets'] = skipped
        return result

    @staticmethod
    def summary_type(value: str) -> str:
        label = value.casefold().strip().rstrip(':').strip()
        if label in {'ist', 'actual', 'total', 'summe', 'gesamt'}:
            return 'ist'
        if label in {'soll', 'target'}:
            return 'target'
        if label.startswith('zu verplanen') or label in {'carryover'}:
            return 'carry'
        return ''

    @staticmethod
    def period(entry: dict[str, object]) -> str:
        def day(value: object) -> str:
            if isinstance(value, date):
                return value.strftime('%d.%m.%Y')
            for pattern in ('%Y-%m-%d', '%d.%m.%Y', '%Y/%m/%d'):
                try:
                    return datetime.strptime(str(value).strip(), pattern).strftime('%d.%m.%Y')
                except ValueError:
                    continue
            return str(value or '').strip()

        period = str(entry.get('period') or '')
        if not period and (entry.get('start') or entry.get('end')):
            period = day(entry.get('start')) + '-' + day(entry.get('end'))
        period = re.sub(r'(?<!\d)20\d{2}[-/]\d{1,2}[-/]\d{1,2}(?!\d)',
                        lambda match: day(match.group(0)), period)
        time = str(entry.get('time') or '').strip()
        return ' '.join(part for part in (period, time) if part).translate(str.maketrans('–—−', '---'))

    @classmethod
    def issues(cls, summaries: list[dict[str, object]], totals: list[float],
               years: tuple[int, ...]) -> list[str]:
        issues: list[str] = []
        for summary in summaries:
            label, values, formulas = summary['label'], summary['values'], summary['formulas']
            if not isinstance(label, str) or not isinstance(values, tuple) or not isinstance(formulas, tuple):
                continue
            kind = cls.summary_type(label)
            if kind == 'ist':
                issues.extend(
                    f'{year}: course rows total {total:g} UE, but the saved total is {value}.'
                    for year, total, value in zip(years, totals, values) if total != value
                )
            elif kind == 'carry' and len(years) > 1 and formulas[-1] is None:
                issues.append(f'The remaining UE for {years[-1]} is missing.')
        return issues


def main() -> int:
    try:
        data = WorkbookPreview().read(BytesIO(sys.stdin.buffer.read()))
    except WorkbookError as exc:
        print(json.dumps({'error': str(exc)}))
        return 0
    print(json.dumps({'sheets': data}, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

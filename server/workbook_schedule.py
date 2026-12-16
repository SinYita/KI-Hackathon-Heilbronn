"""Build schedules from existing workbook assignments and reviewed corrections."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from functools import lru_cache
from deputat_preview import WorkbookPreview
from qualifications import ROOT, profiles
from allocation import Block, ONLINE, School, allocate

from qualifications import LANGUAGES, LEVELS, requirement, checked_evidence, qualification_issue, teacher_key
from pydantic import BaseModel, Field


AIM_WORKBOOK = '5c333e2f818fe852a6777a8b9b5e6a8ec80b2e246ab51d3751b7bbffe891583d'
AIM_PENDING = {('Planung 5', 18), ('Planung 5', 19), ('Planung 5', 20), ('Planung 7', 17)}
TIME_RANGE = re.compile(r'(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})')


def course_identity(sheet: str, row: dict) -> tuple[str, str, tuple[str,...]]:
    # Preserve pending decisions when a workbook is re-saved or a row moves.
    return (re.sub(r'\s+', '', sheet.casefold()), ' '.join(row['title'].casefold().split()),
            tuple(re.findall(r'\d{1,2}\.\d{1,2}\.\d{4}',row['period'])[:2]))


@lru_cache(maxsize=1)
def pending_identities() -> set[tuple[str, str, tuple[str,...]]]:
    with (ROOT / 'deputat.xlsx').open('rb') as source:
        return {course_identity(sheet['sheet'],row) for sheet in WorkbookPreview(False).read(source)
                for row in sheet['courses'] if (sheet['sheet'],row['row']) in AIM_PENDING}


class WorkbookScheduleError(ValueError):
    """The workbook schedule cannot be completed with the supplied data."""


class RowCorrection(BaseModel):
    sheet: str
    row: int
    teacher: str = Field(default='', max_length=120)
    room: str = Field(default='', max_length=120)
    time: str = Field(default='', max_length=32)
    dates: list[date] = Field(max_length=300)
    ue: int = Field(ge=0, le=24)
    evidence: str = Field(default='', max_length=500)
    language: str = ''
    level: str = ''
    qualification_evidence: str = Field(default='', max_length=500)


@dataclass(frozen=True)
class Session:
    id: str
    course: str
    teacher: str
    room: str
    start: datetime
    end: datetime
    ue: int
    qualification_title: str

    def record(self) -> dict[str, object]:
        return {'id': self.id, 'course': self.course, 'teacher': self.teacher, 'room': self.room,
                'qualification_title': self.qualification_title, 'start': self.start.isoformat(), 'end': self.end.isoformat(), 'ue': self.ue}


class WorkbookScheduler:
    def rows(self, imported: dict) -> list[dict]:
        result = []
        for sheet in imported['sheets']:
            for row in sheet['courses']:
                teacher = row.get('teacher', '')
                if not teacher and re.fullmatch(r'Planung\s*[1-9]\d?', sheet['sheet'], re.IGNORECASE):
                    teacher = 'Planung ' + re.search(r'\d+', sheet['sheet'])[0]
                room = row.get('room', '')
                if not room and re.search(r'\bonline\b', row['title'], re.IGNORECASE):
                    room = 'Online'
                units = row.get('suggestions', {}).get('units')
                units = int(units) if type(units) in (int, float) and float(units).is_integer() and 0 < units <= 24 else None
                years = list(row.get('years', sheet.get('years', [2027, 2028])))
                original = list(row['ue'])
                dates = [day for day in row['dates'] if int(day[:4]) in years]
                time = TIME_RANGE.search(row['period'])
                time_text = time[0] if time else ''
                if time:
                    try:
                        start, end = (datetime.strptime(value, '%H:%M').time() for value in time.groups())
                        if end <= start:
                            time_text = ''
                    except ValueError:
                        time_text = ''
                aim = imported['sha256'] == AIM_WORKBOOK and (sheet['sheet'], row['row']) in AIM_PENDING
                if not aim and not imported.get('origin') and re.fullmatch(r'Planung\s*[57]',sheet['sheet'],re.I):
                    aim = course_identity(sheet['sheet'],row) in pending_identities()
                zero = all(amount == 0 for amount in original)
                issues = []
                if imported.get('origin') == 'description':
                    issues.append('Confirm the proposed dates, resources, UE and any holiday exceptions.')
                if imported.get('origin') == 'renewal':
                    issues.append('Confirm the target-year calendar, available teacher, room and dates.')
                if imported.get('origin')=='calendar':
                    issues.extend(row.get('renewal_issues',[]))
                if aim:
                    issues.append('Awaiting aim confirmation of pre-Christmas cancellations, UE per session, and make-up dates.')
                automatic = not imported.get('origin')
                if automatic and teacher.casefold() == 'auto':
                    teacher = ''
                if automatic and room.casefold() == 'auto':
                    room = ''
                if not zero:
                    warning = qualification_issue(teacher, row['title'])
                    if automatic and not teacher and any(not qualification_issue(k, row['title']) for k in profiles()):
                        warning = ''
                    if warning:
                        issues.append(warning)
                    if not teacher and not automatic:
                        issues.append('Teacher assignment is missing.')
                    if not room and not automatic:
                        issues.append('Room or online delivery is missing.')
                    if not dates:
                        issues.append('Session dates are missing or could not be determined.')
                    if not time_text:
                        issues.append('Teaching time is missing.')
                    if units is None:
                        issues.append('UE per session is missing.')
                    if any(amount is None for amount in original):
                        issues.append('Annual UE is missing.')
                    if dates and units is not None and self.annual(dates, units, years) != original:
                        issues.append('Session dates and UE per session do not match annual UE.')
                    issues.extend(warning for warning in row['issues'] if 'one year' in warning or 'outside' in warning)
                language, level = requirement(row['title'])
                result.append(dict(language=language, level=level, sheet=sheet['sheet'], row=row['row'], title=row['title'], period=row['period'],
                                   years=years, baseline_dates=row.get('baseline_dates', []), annual_ue=original, teacher=teacher, room=room, dates=dates if not zero else [],
                                   time=time_text, ue=units if not zero else 0, issues=issues, aim_pending=aim))
        return result

    @staticmethod
    def annual(dates: list[str], ue: int, years: list[int]) -> list[int]:
        return [sum(day.startswith(f'{year}-') for day in dates) * ue for year in years]

    def build(self, imported: dict, corrections: list[RowCorrection], school: School | None = None) -> dict:
        school = school or School()
        rows = self.rows(imported)
        blocks: list[list[Block]] = []
        assignments: list[tuple[dict, str, str]] = []
        keyed = {(row['sheet'], row['row']): row for row in rows}
        changes = {(entry.sheet, entry.row): entry for entry in corrections}
        if len(changes) != len(corrections) or any(key not in keyed for key in changes):
            raise WorkbookScheduleError('A reviewed row is missing or listed more than once.')
        pending = []
        sessions = []
        approved = []
        for key, row in keyed.items():
            correction = changes.get(key)
            if row['issues'] and correction is None:
                pending.append(row)
                continue
            identifier = f'{key[0]}!{key[1]}'
            dates = [day.isoformat() for day in correction.dates] if correction else row['dates']
            ue = correction.ue if correction else row['ue']
            if ue is None:
                raise WorkbookScheduleError(f'{identifier}: UE per session is required.')
            if len(set(dates)) != len(dates):
                raise WorkbookScheduleError(f'{identifier}: duplicate session dates.')
            annual = self.annual(dates, ue, row['years'])
            if any(int(day[:4]) not in row['years'] for day in dates):
                raise WorkbookScheduleError(f'{identifier}: a session falls in a year without a UE column.')
            if correction:
                evidence_needed = (bool(row['issues']) or (correction.teacher.strip() and correction.teacher.strip() != row['teacher']) or row['aim_pending'] or annual != row['annual_ue'] or
                                   not set(dates).issubset(row['dates']) or
                                   bool(row['time'] and correction.time and correction.time != row['time']) or
                                   bool(row['room'] and correction.room and correction.room != row['room']))
                if evidence_needed and len(correction.evidence.strip()) < 4:
                    raise WorkbookScheduleError(f'{identifier}: add the confirmed source for the changes or outstanding issue.')
            if bool(dates) != bool(ue):
                raise WorkbookScheduleError(f'{identifier}: enter both session dates and UE, or leave both at zero for no sessions.')
            teacher = (correction.teacher.strip() if correction else '') or row['teacher']
            room = (correction.room.strip() if correction else '') or row['room']
            time = (correction.time.strip() if correction else '') or row['time']
            if not imported.get('origin'):
                teacher = '' if teacher.casefold() == 'auto' else teacher
                room = '' if room.casefold() == 'auto' else room
            qualification_source = None
            if dates:
                language, level = requirement(row['title'])
                if correction and (correction.language or correction.level):
                    if ((language and correction.language and language != correction.language) or
                        (level and correction.level and level != correction.level) or not correction.evidence.strip()):
                        raise WorkbookScheduleError(f'{identifier}: confirmed requirements must agree with the source course.')
                    language, level = correction.language or language, correction.level or level
                required = f'{language} {level}'
                warning = qualification_issue(teacher, required) if teacher else ''
                if warning or language not in LANGUAGES or level not in LEVELS:
                    raise WorkbookScheduleError(f'{identifier}: {warning or "Confirm the course requirements."}')
                candidates = [teacher] if teacher else [k for k in profiles() if not qualification_issue(k, required)]
                if not candidates:
                    raise WorkbookScheduleError(f'{identifier}: no verified teacher for {required}.')
                times = TIME_RANGE.fullmatch(time)
                if not times or (imported.get('origin') and (not teacher or not room)):
                    raise WorkbookScheduleError(f'{identifier}: teacher, room and start/end time are required.')
                opening, closing = [datetime.strptime(value, '%H:%M').time() for value in times.groups()]
                if closing <= opening:
                    raise WorkbookScheduleError(f'{identifier}: the end time must be after the start.')
                if (closing.hour-opening.hour)*60+closing.minute-opening.minute < ue*45:
                    raise WorkbookScheduleError(f'{identifier}: the time slot is too short for {ue} UE of 45 minutes.')
                blocks.append([Block(identifier, tuple(date.fromisoformat(d) for d in sorted(dates)),
                                     opening.hour*60 + opening.minute, closing.hour*60 + closing.minute, ue,
                                     candidates, [room] if room else school.rooms)])
            approved.append(dict(sheet=key[0], row=key[1], original_ue=row['annual_ue'], reviewed_ue=annual,
                                 qualification_evidence=qualification_source, evidence=correction.evidence if correction else None, teacher=teacher, room=room,
                                 dates=dates, ue=ue, time=time))
            if dates:
                assignments.append((approved[-1], row['title'], required))
        try:
            picks, status = allocate(blocks, school)
        except ValueError as exc:
            raise WorkbookScheduleError(str(exc)) from exc
        for (review, title, required), pick in zip(assignments, picks):
            block = pick.block
            review.update(teacher=pick.teacher, room=pick.room, qualification_evidence=checked_evidence(pick.teacher, required))
            for current in block.dates:
                start, end = (datetime(current.year, current.month, current.day, t//60, t%60) for t in (block.start, block.end))
                sessions.append(Session(f'{block.label}/{current}', title, pick.teacher, pick.room, start, end, block.ue, required))
        self.check_conflicts(sessions)
        records = [session.record() for session in sorted(sessions, key=lambda session: (session.start, session.id))]
        return {'sessions': records, 'approved': approved, 'pending': pending,
                'solver': {'engine': 'CP-SAT', 'status': status, 'courses': len(picks)}}

    @staticmethod
    def check_conflicts(sessions: list[Session]) -> None:
        active: dict[tuple[str, str], Session] = {}
        for session in sorted(sessions, key=lambda entry: entry.start):
            resources = [('teacher', teacher_key(session.teacher))] if session.teacher.strip() else []
            if session.room.strip() and session.room.casefold().strip() not in ONLINE:
                resources.append(('room', session.room))
            for kind, label in resources:
                key = (kind, label.casefold().strip())
                previous = active.get(key)
                if previous and previous.end > session.start:
                    raise WorkbookScheduleError(f'{kind.title()} conflict for {label}: {previous.id} overlaps {session.id} from {session.start:%Y-%m-%d %H:%M} to {min(previous.end, session.end):%H:%M}.')
                active[key] = session

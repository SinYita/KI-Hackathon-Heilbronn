"""Read-only expansion and resource checks for Assistant schedule previews."""
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError
from allocation import School
from school_calendar import is_public_holiday
from qualifications import active_profiles, profiles, qualification_issue, teacher_key
from workbook_schedule import ONLINE, TIME_RANGE
from schedule_options import Calendar, Conditions, Occupancy, published_bookings, schedule_options, time_range


class Course(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    ue: int = Field(strict=True, ge=1, le=24)
    teacher: str = Field(default='', max_length=150)
    room: str = Field(default='', max_length=150)
    time: str = Field(default='', max_length=32)
    dates: list[date] = Field(default_factory=list, max_length=300)


class Pattern(Course):
    start: Optional[date] = None
    end: Optional[date] = None
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    interval_weeks: int = Field(default=1, ge=1, le=52)
    exclude: list[date] = Field(default_factory=list, max_length=300)
    include: list[date] = Field(default_factory=list, max_length=300)

    def expand(self) -> Course:
        days = set(self.dates)
        if self.start or self.end or self.weekdays:
            if not self.start or not self.end or not self.weekdays or not set(self.weekdays) <= set(range(1, 8)):
                raise ValueError('Confirm both boundary dates and the teaching weekdays.')
            span = (self.end - self.start).days
            if not 0 <= span <= 730:
                raise ValueError('Choose a date range of up to two years.')
            # The week containing the start date anchors the recurrence.
            days = set()
            for offset in range(span + 1):
                day = self.start + timedelta(days=offset)
                week = (offset + self.start.weekday()) // 7
                if day.isoweekday() in self.weekdays and week % self.interval_weeks == 0:
                    days.add(day)
        elif len(days) != len(self.dates):
            raise ValueError('A course lists the same session date twice.')
        if not set(self.exclude) <= days or set(self.exclude) & set(self.include):
            raise ValueError('Check the dates of the requested exceptions.')
        days = (days - set(self.exclude)) | set(self.include)
        if not 1 <= len(days) <= 300:
            raise ValueError('The rule must produce between 1 and 300 sessions per course.')
        return Course(**(self.model_dump() | {'dates':sorted(days)}))


class Move(BaseModel):
    index: int = Field(ge=0)
    source: date = Field(alias='from')
    to: date


def preview(payload: dict[str, Any]) -> dict[str, Any]:
    database = Path(os.environ.get('PLANBAR_SCHEDULE_DB') or Path(__file__).resolve().parent.parent / '.planbar-schedule.sqlite3')
    if 'lookup' in payload:
        from schedule_lookup import lookup
        return lookup(database, payload['lookup'])
    calendar = Calendar.model_validate(payload['calendar']) if payload.get('calendar') is not None else None
    if 'conditions' in payload:
        return schedule_options(Conditions.model_validate(payload['conditions']), calendar, database)
    school = School()
    bookings, directory = published_bookings(database, school)
    token = active_profiles.set(directory)
    try:
        known = Occupancy([*(calendar.bookings if calendar else []), *bookings], school.availability)
        return verify_preview(payload, calendar, known)
    finally:
        active_profiles.reset(token)


def verify_preview(payload: dict[str, Any], calendar: Optional[Calendar], known: Occupancy) -> dict[str, Any]:
    entries = payload.get('patterns') if 'patterns' in payload else payload.get('previous')
    if not isinstance(entries,list) or not 1 <= len(entries) <= 100:
        raise ValueError('Enter between one and 100 courses.')
    if 'patterns' in payload:
        courses = [Pattern.model_validate(item).expand() for item in entries]
    else:
        courses = [Course.model_validate(item) for item in entries]
    change = ''
    if 'move' in payload:
        move = Move.model_validate(payload['move'])
        if move.index >= len(courses):
            raise ValueError('Select the course containing the session.')
        course = courses[move.index]
        if course.dates.count(move.source) != 1 or move.to in course.dates:
            raise ValueError('Select one existing session and a different, unused date.')
        course.dates = sorted(move.to if day == move.source else day for day in course.dates)
        change = f'{course.title}: {move.source} → {move.to} · UE change: 0'
    busy: dict[tuple[str,str,date], list[tuple[str,str,str]]] = {}
    issues = []
    blockers = []
    for index, course in enumerate(courses, 1):
        if not course.dates or len(set(course.dates)) != len(course.dates):
            raise ValueError('A course must have unique session dates.')
        label = f'Course {index} ({course.title})'
        if payload.get('model') and course.teacher.strip().isdigit():
            course.teacher = ''
        if payload.get('bounds'):
            first, last = (date.fromisoformat(payload['bounds'][key]) for key in ('start', 'end'))
            if any(day < first or day > last for day in course.dates):
                raise ValueError(f'{label}: a session falls outside {first} to {last}.')
        if course.teacher:
            name = course.teacher.strip().casefold()
            matches = [p['name'] for p in profiles().values() if name in p['name'].casefold().split()]
            if teacher_key(course.teacher) not in profiles() and matches:
                if len(matches) > 1:
                    raise ValueError('Select a teacher for '+label+': '+', '.join(matches))
                course.teacher = matches[0]
        for attr in ('teacher','room','time'):
            if not getattr(course, attr).strip():
                issues.append(f'{label}: {attr} needed.')
        if not course.time:
            continue
        times = TIME_RANGE.fullmatch(re.sub('[–—]', '-', course.time.strip()))
        if not times:
            raise ValueError('Enter teaching times as HH:MM-HH:MM.')
        start,end = [datetime.strptime(t,'%H:%M').strftime('%H:%M') for t in times.groups()]
        if end <= start:
            raise ValueError('End time must be after start time.')
        course.time = start+'-'+end
        for day in course.dates:
            if is_public_holiday(day) or (calendar and day in calendar.closures):
                blockers.append(f'{label}: {day} is a blocked calendar date.')
        if course.teacher or course.room or calendar:
            opening, closing = time_range(course.time)
            if payload.get("verifyChoice"):
                issue = qualification_issue(course.teacher, course.title)
                if issue:
                    blockers.append(issue)
                if not calendar or (course.room.casefold() not in ONLINE and course.room not in calendar.rooms):
                    blockers.append(f"{label}: the selected room is no longer available.")
                if course.ue * 45 > closing - opening:
                    blockers.append(f"{label}: the selected UE do not fit this time.")
            for day in course.dates:
                for kind, resource in (('teacher', course.teacher), ('room', course.room)):
                    rule = known.availability.get(teacher_key(resource)) if kind == 'teacher' else None
                    if rule and not rule.permits(day, opening, closing):
                        blockers.append(f'{label}: the teacher is unavailable on {day} at {course.time}.')
                    elif not known.free(kind, resource, [day], opening, closing):
                        blockers.append(f'{label}: {kind} {resource} is already booked on {day} at {course.time}.')

        resources = [('Teacher',teacher_key(course.teacher)), ('Room',course.room.strip().casefold())]
        for kind, name in resources:
            if not name or (kind == 'Room' and name in ONLINE):
                continue
            for day in course.dates:
                busy.setdefault((kind,name,day),[]).append((start,end,label))
    for (kind,name,day), intervals in busy.items():
        last = None
        for current in sorted(intervals):
            if last and current[0] < last[1]:
                issues.append(f'{kind} conflict for {name}: {day} {current[0]}–{min(current[1],last[1])}, {last[2]} / {current[2]}.')
            if last is None or current[1] > last[1]:
                last = current
    return dict(courses=[c.model_dump(mode='json') for c in courses],question='',issues=issues,blockers=blockers,change=change,dashboard_checked=calendar is not None)


if __name__ == '__main__':
    try:
        result = preview(json.load(sys.stdin))
    except (ValueError, TypeError) as error:
        result = {'error': 'Check the course fields: '+str(error.errors()[0]['loc']) if isinstance(error,ValidationError) else str(error)}
    print(json.dumps(result))

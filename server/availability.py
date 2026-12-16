"""Private teacher calendars. Intervals are half-open in Europe/Berlin local time."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import sqlite3
from typing import Any, Optional, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from attendance import TEACHING_ZONE
from qualifications import teacher_key

CLOCK = r'^([01][0-9]|2[0-3]):[0-5][0-9]$'


def minutes(value: str) -> int:
    return int(value[:2])*60 + int(value[3:])


class Period(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: int = Field(strict=True, ge=1, le=7)
    start: str = Field(pattern=CLOCK)
    end: str = Field(pattern=CLOCK)


class Leave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    first: date
    last: date
    start: Optional[str] = Field(default=None, pattern=CLOCK)
    end: Optional[str] = Field(default=None, pattern=CLOCK)

    def span(self) -> tuple[int, int]:
        return (self.first.toordinal()*1440 + (minutes(self.start) if self.start else 0),
                self.last.toordinal()*1440 + (minutes(self.end) if self.end else 1440))


class Hours(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # None preserves the existing unrestricted calendar. [] explicitly blocks every day.
    weekly: Optional[list[Period]] = Field(max_length=100)

    @model_validator(mode='after')
    def validate_periods(self) -> Hours:
        if self.weekly is not None:
            self.weekly.sort(key=lambda slot: (slot.day, slot.start))
            previous: Optional[Period] = None
            for slot in self.weekly:
                if slot.start >= slot.end:
                    raise ValueError('Each teaching period must end after it starts.')
                if previous and previous.day == slot.day and previous.end > slot.start:
                    raise ValueError('Weekly teaching hours overlap. Combine or separate the periods.')
                previous = slot
        return self


class DatedHours(Hours):
    effective: date
    through: Optional[date] = None

    @model_validator(mode='after')
    def validate_dates(self) -> DatedHours:
        if self.through and self.through < self.effective:
            raise ValueError('The end date must be on or after the start date.')
        return self


class RemoveHours(BaseModel):
    model_config = ConfigDict(extra='forbid')
    remove: date


class TimeOff(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scope: Literal['leave']
    leave: list[Leave] = Field(max_length=300)


class Availability(Hours):
    # Existing rows have only a baseline and leave. Later rules replace, never extend, the baseline.
    changes: list[DatedHours] = Field(default_factory=list, max_length=500)
    leave: list[Leave] = Field(max_length=300)

    @model_validator(mode='after')
    def validate_ranges(self) -> Availability:
        self.changes.sort(key=lambda item: item.effective)
        if len({item.effective for item in self.changes}) != len(self.changes):
            raise ValueError('Choose only one rule per effective date.')
        self.leave.sort(key=lambda item: item.span())
        end = 0
        for item in self.leave:
            a, b = item.span()
            if (item.start is None) != (item.end is None) or a >= b:
                raise ValueError('Enter a complete leave period with the end after the start.')
            if a < end:
                raise ValueError('Leave periods overlap. Merge them or change the dates.')
            end = b
        return self

    def weekly_on(self, day: date) -> Optional[list[Period]]:
        return next((rule.weekly for rule in reversed(self.changes)
                     if rule.effective <= day and (rule.through is None or day <= rule.through)), self.weekly)

    def within_hours(self, day: date, start: int, end: int) -> bool:
        weekly = self.weekly_on(day)
        if weekly is not None:
            cursor = start
            for period in weekly:
                if period.day == day.isoweekday() and minutes(period.start) <= cursor < minutes(period.end):
                    cursor = minutes(period.end)
                    if cursor >= end:
                        break
            if cursor < end:
                return False
        return True

    def outside_leave(self, day: date, start: int, end: int) -> bool:
        offset = day.toordinal()*1440
        for item in self.leave:
            a, b = item.span()
            if a >= offset + end:
                break
            if offset + start < b:
                return False
        return True

    def permits(self, day: date, start: int, end: int) -> bool:
        return self.within_hours(day, start, end) and self.outside_leave(day, start, end)

    def edited(self, edit: CalendarEdit, today: date) -> Availability:
        if isinstance(edit, Availability):
            # Legacy clients cannot silently discard or rewrite effective dates.
            if edit.changes != self.changes or (self.changes and edit.weekly != self.weekly):
                raise ValueError('Reload Profile to edit scheduled teaching hours.')
            return edit
        if isinstance(edit, TimeOff):
            return Availability(weekly=self.weekly, changes=self.changes, leave=edit.leave)
        effective = edit.effective if isinstance(edit, DatedHours) else edit.remove
        changes = [r for r in self.changes if r.effective != effective]
        if isinstance(edit, DatedHours):
            if effective < today:
                raise ValueError('Teaching hours cannot start in the past.')
            if edit.through and any(effective < r.effective <= edit.through for r in changes):
                raise ValueError('This period overlaps a scheduled change. Choose an earlier end date.')
            if any(r.through and r.effective < effective <= r.through for r in changes) and effective > today:
                raise ValueError('This date is already covered. Edit those hours or start after the end date.')
            # Editing an active temporary period keeps its history but replaces its remaining days.
            if effective == today:
                changes = [r.model_copy(update={'through': today - timedelta(days=1)})
                           if r.through and r.effective < today <= r.through else r for r in changes]
            changes.append(edit)
        elif effective <= today:
            raise ValueError('Only future changes can be removed.')
        return Availability(weekly=self.weekly, changes=changes, leave=self.leave)


CalendarEdit = Union[DatedHours, RemoveHours, TimeOff, Availability]


def calendars(db: sqlite3.Connection) -> dict[str, Availability]:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_availability'").fetchone():
        return {}
    return {key: Availability.model_validate_json(payload)
            for key, payload in db.execute('SELECT teacher,payload FROM teacher_availability')}


def local(value: str) -> datetime:
    instant = datetime.fromisoformat(value)
    return instant.astimezone(TEACHING_ZONE) if instant.tzinfo else instant.replace(tzinfo=TEACHING_ZONE)


def permits_session(settings: Availability, start: str, end: str) -> bool:
    a, b = local(start), local(end)
    return a.date() == b.date() and settings.permits(a.date(), a.hour*60+a.minute, b.hour*60+b.minute)


def require_available(rules: dict[str, Availability], teacher: str, start: str, end: str) -> None:
    rule = rules.get(teacher_key(teacher))
    if rule and not permits_session(rule, start, end):
        raise ValueError(f'Teacher conflict on {local(start):%d %b %Y at %H:%M}. '
                         'The teacher is unavailable. Choose a different teacher or time.')


def personal_calendar(db: sqlite3.Connection, teacher: str, update: Optional[CalendarEdit],
                      base_version: int, *, preview: bool = False) -> dict[str, Any]:
    saved = calendars(db)
    current = saved.get(teacher, Availability(weekly=None, leave=[]))
    revision = 0
    if teacher in saved:
        revision = db.execute('SELECT version FROM teacher_availability WHERE teacher=?', (teacher,)).fetchone()[0]
    now = datetime.now(TEACHING_ZONE)
    previous = current
    if update is not None:
        update = current.edited(update, now.date())
    if update is not None and (not revision or update != current):
        if revision != base_version:
            raise ValueError('Availability changed in another window. Reload this form before editing again.')
        if not preview:
            db.execute('CREATE TABLE IF NOT EXISTS teacher_availability '
                       '(teacher TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)')
            revision += 1
            db.execute('INSERT OR REPLACE INTO teacher_availability VALUES (?,?,?)',
                       (teacher, revision, update.model_dump_json()))
        current = update
    conflicts = []
    for (payload,) in db.execute("SELECT payload FROM plans WHERE json_extract(payload,'$.status')='published'"):
        plan = json.loads(payload)
        for session in plan['sessions']:
            if session['id'] in plan.get('actuals', {}) or teacher_key(session['teacher']) != teacher:
                continue
            start, end = session['start'], session['end']
            if local(end) > now and not permits_session(current, start, end):
                a, b = local(start), local(end)
                span = (a.date(), a.hour*60+a.minute, b.hour*60+b.minute)
                reasons = []
                if not current.outside_leave(*span):
                    reasons.append('leave')
                if a.date() != b.date() or not current.within_hours(*span):
                    reasons.append('hours')
                conflicts.append(dict(new_conflict=bool(preview and previous.within_hours(*span) and 'hours' in reasons),
                                      reasons=reasons, plan=plan['id'], session=session['id'], course=session['course'],
                                      start=start, end=end, room=session['room'], ue=session['ue'],
                                      lesson=session))
    payload = current.model_dump(mode='json')
    for rule in payload['changes']:
        if rule.get('through') is None:
            rule.pop('through', None)
    return dict(teacher=teacher, today=now.date().isoformat(), version=revision, availability=payload,
                conflicts=sorted(conflicts, key=lambda x:x['start']))

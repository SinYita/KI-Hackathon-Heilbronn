"""Validate effective bookings inside the same transaction as the change."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, date, timedelta
import json
import sqlite3
from typing import Any

from pydantic import BaseModel, Field
from qualifications import checked_evidence, teacher_key, profiles
from workbook_schedule import ONLINE
from availability import calendars, require_available
from school_calendar import is_public_holiday
from attendance import TEACHING_ZONE, end_in_utc, synchronize_attendance


class TeacherDetails(BaseModel):
    firstName: str = Field(min_length=1, max_length=80)
    lastName: str = Field(min_length=1, max_length=80)
    quota: int = Field(strict=True, ge=1, le=2000)
    color: str = Field(pattern=r'^#[a-fA-F0-9]{6}$')
    preferredDays: list[int] = Field(min_length=1, max_length=7)
    languages: list[str] = Field(min_length=1, max_length=4)
    revision: int = Field(default=0, ge=0)


class SessionChange(BaseModel):
    plan: str
    session: str
    expected_start: str
    expected_teacher: str
    teacher: str = ''
    weeks: int = Field(default=0, ge=0, le=52)


def effective(session: dict[str, Any], actual: dict[str, Any]) -> tuple[datetime, datetime, str]:
    start, end = (datetime.fromisoformat(session[key]) for key in ('start', 'end'))
    if actual.get('date'):
        shift = date.fromisoformat(actual['date']) - start.date()
        start, end = start + shift, end + shift
    return start, end, actual.get('teacher') or session['teacher']


def check_bookings(db: sqlite3.Connection, plans: list[dict[str, Any]],
                   selected: set[tuple[str, str]] | None = None) -> None:
    occupied: dict[tuple[str, str], list[tuple[datetime, datetime, str]]] = defaultdict(list)
    updated = {plan['id'] for plan in plans}

    def add(plan: dict[str, Any], checking: bool) -> None:
        for session in plan['sessions']:
            if selected is not None and ((plan['id'], session['id']) in selected) != checking:
                continue
            actual = plan.get('actuals', {}).get(session['id'], {})
            if actual.get('status') == 'cancelled':
                continue
            start, end, teacher = effective(session, actual)
            start, end = (value.replace(tzinfo=TEACHING_ZONE) if value.tzinfo is None
                          else value.astimezone(TEACHING_ZONE) for value in (start, end))
            resources = [('Teacher', teacher_key(teacher))]
            room = session['room'].strip().casefold()
            if room and room not in ONLINE:
                resources.append(('Room', room))
            for key in resources:
                if checking:
                    for other_start, other_end, title in occupied[key]:
                        if start < other_end and other_start < end:
                            label = profiles().get(key[1], {}).get('name', key[1]) if key[0]=='Teacher' else session['room']
                            raise ValueError(f"{key[0]} conflict for {label} on {start:%d %b %Y} "
                                             f"{max(start,other_start):%H:%M}–{min(end,other_end):%H:%M}. "
                                             f"{session['course']} overlaps {title}. Change the time or {key[0].lower()}.")
                occupied[key].append((start, end, session['course']))

    for identifier, payload in db.execute("SELECT id,payload FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled')"):
        if identifier not in updated:
            add(json.loads(payload), False)
    if selected is not None:
        for plan in plans:
            add(plan, False)
    for plan in plans:
        add(plan, True)


def review_changes(db: sqlite3.Connection, changes: list[SessionChange], actor: dict[str, str],
                   now: datetime) -> dict[str, dict[str, Any]]:
    """Build and check the whole proposal in memory, including moves between selected slots."""
    plans: dict[str, dict[str, Any]] = {}
    selected: set[tuple[str, str]] = set()
    rules = calendars(db)
    for change in changes:
        if bool(change.teacher) == bool(change.weeks) or (change.plan,change.session) in selected:
            raise ValueError('Choose one change for each session.')
        selected.add((change.plan,change.session))
        if change.plan not in plans:
            row = db.execute('SELECT payload FROM plans WHERE id=?',(change.plan,)).fetchone()
            if not row:
                raise ValueError('Schedule not found.')
            plans[change.plan] = json.loads(row[0])
        plan = plans[change.plan]
        item = next((s for s in plan['sessions'] if s['id']==change.session), None)
        if (plan['status']!='published' or not item or item['start']!=change.expected_start
                or teacher_key(item['teacher'])!=change.expected_teacher or change.session in plan.get('actuals',{})
                or end_in_utc(item['end']) <= now):
            raise ValueError('This session has ended or changed. Reopen the schedule to check it.')
        before = dict(item)
        if change.teacher:
            title = item.get('qualification_title') or item['course']
            if plan.get('mode')!='workbook':
                title += ' '+item.get('skill','')
            item['qualification'] = checked_evidence(change.teacher,title)
            item.setdefault('original_teacher',item['teacher'])
            item['teacher'] = teacher_key(change.teacher)
        else:
            for field in ('start','end'):
                item[field] = (datetime.fromisoformat(item[field])+timedelta(weeks=change.weeks)).isoformat()
            if is_public_holiday(date.fromisoformat(item['start'][:10])):
                raise ValueError('The proposed date is a school holiday. Choose a different week.')
        require_available(rules, item['teacher'], item['start'], item['end'])
        plan.setdefault('changes',[]).append(dict(before=before,after=dict(item),actor=actor,at=now.isoformat()))
    check_bookings(db,list(plans.values()),selected)
    return plans


def change_sessions(db: sqlite3.Connection, changes: list[SessionChange], actor: dict[str, str],
                    now: datetime) -> dict[str, int]:
    plans = review_changes(db, changes, actor, now)
    for identifier, plan in plans.items():
        plan['sessions'].sort(key=lambda s:s['start'])
        plan['attendance_version'] = plan.get('attendance_version',0)+1
        plan = synchronize_attendance(plan, now)
        db.execute('UPDATE plans SET payload=? WHERE id=?',(json.dumps(plan),identifier))
    return dict(changed=len(changes))

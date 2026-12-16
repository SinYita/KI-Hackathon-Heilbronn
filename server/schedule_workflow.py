"""Solve, publish and settle validated Planbar schedules."""

from base64 import b64decode
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import json
import os
import hashlib
import re
import sqlite3
import sys
from uuid import uuid4, uuid5, UUID, NAMESPACE_URL
from renewal import Calendar, baseline_sections, proposal, restrictions, section_id, verify_sessions
from annual_settlement import AnnualDecision, reconcile, workbook_comparison
from shared_tickets import Cover, Request, tickets
from school_ledger import school_year, guard_closed_years, fingerprint as review_fingerprint
from registrar import TeacherDetails, SessionChange, change_sessions, check_bookings, effective
from attendance import TEACHING_ZONE, synchronize_attendance, end_in_utc
from qualifications import active_profiles, checked_evidence, directory_with_evidence, LANGUAGES, profiles, qualification_issue, teacher_key, requirement, LEVELS
from typing import Optional
from urllib.parse import urlsplit

from ortools.sat.python import cp_model
from pydantic import BaseModel, Field, ValidationError

from deputat_preview import WorkbookError, WorkbookPreview
from availability import Availability, CalendarEdit, TimeOff, personal_calendar, calendars, permits_session, require_available
from allocation import School, DEFAULT_ROOMS
from school_calendar import dashboard_holidays, is_public_holiday
from schedule_options import Calendar as AssistantCalendar, Conditions, find_options, school_bookings
from workbook_schedule import RowCorrection, WorkbookScheduler, Session, TIME_RANGE


class Slot(BaseModel):
    start: datetime
    end: datetime
    teacher: str
    room: str


class Teacher(BaseModel):
    skills: set[str]
    available: list[tuple[datetime, datetime]]
    annual_target: dict[int, int]
    opening_carry: dict[int, int] = Field(default_factory=dict)


class Room(BaseModel):
    capacity: int = Field(gt=0)
    available: list[tuple[datetime, datetime]]


class Lesson(BaseModel):
    qualification_title: str = ""
    id: str
    course: str
    skill: str
    size: int = Field(gt=0)
    ue: int = Field(gt=0)
    confirmed: bool
    holiday_exception: bool = False
    slots: list[Slot]


class Plan(BaseModel):
    teachers: dict[str, Teacher]
    rooms: dict[str, Room]
    holidays: set[str]
    lessons: list[Lesson] = Field(min_length=1, max_length=2500)


class Actual(BaseModel):
    qualification: Optional[dict] = None
    teacher: str
    date: str
    status: str
    ue: int = Field(ge=0)


class ReviewRow(BaseModel):
    sheet: str
    row: int
    dates: list[date] = Field(max_length=300)
    ue: int = Field(gt=0)
    evidence: str = Field(min_length=3, max_length=500)
    corrected_time: str = Field(default="", max_length=32)
    skill: str = Field(min_length=1)
    size: int = Field(gt=0)
    holiday_exception_dates: set[date] = Field(default_factory=set)


class Resources(BaseModel):
    teachers: dict[str, Teacher]
    rooms: dict[str, Room]
    holidays: set[str] = Field(default_factory=set)


class DescribedCourse(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    dates: list[date] = Field(min_length=1, max_length=300)
    ue: int = Field(gt=0, le=24, strict=True)
    teacher: str = Field(max_length=150)
    room: str = Field(max_length=150)
    time: str = Field(max_length=32)


class Assignment(BaseModel):
    id: str = Field(min_length=1, max_length=150)
    teacher: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=300)
    language: str
    level: str

    def checked(self) -> dict:
        if self.language not in LANGUAGES or self.level not in LEVELS:
            raise WorkflowError("Confirm the course language and CEFR level.")
        language, level = requirement(self.title)
        if (language and language != self.language) or (level and level != self.level):
            raise WorkflowError("Course title and selected language or level disagree.")
        return checked_evidence(self.teacher, f"{self.language} {self.level}")


class Credential(BaseModel):
    teacher: str = Field(min_length=1, max_length=120)
    language: str
    level: str
    source: str = Field(min_length=1, max_length=500)


class PublicationActor(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=120)


class SchedulingCalendar(BaseModel):
    rooms: list[str] = Field(max_length=100)
    closures: set[date] = Field(default_factory=set, max_length=500)


class AssistantChoice(BaseModel):
    model_config = {"extra": "forbid"}
    conditions: Conditions
    calendar: AssistantCalendar
    option_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class Command(BaseModel):
    # These fields do not change legacy draft or publication receipt fingerprints.
    assistant_choice: Optional[AssistantChoice] = Field(default=None, exclude=True)
    actor_role: str = Field(default='',exclude=True)
    staff_ids: list[str] = Field(default_factory=list,exclude=True)
    ticket: Optional[Request] = Field(default=None,exclude=True)
    item_index: Optional[int] = Field(default=None,ge=0,exclude=True)
    decision: str = Field(default='',exclude=True)
    reason: str = Field(default='',max_length=500,exclude=True)
    hours_review: str = Field(default='', max_length=64, exclude=True)
    availability: Optional[CalendarEdit] = Field(default=None, exclude=True)
    teacher_details: Optional[TeacherDetails] = None
    changes: list[SessionChange] = Field(default_factory=list, max_length=2500)
    cancellations: dict[str, list[str]] = Field(default_factory=dict, max_length=300)
    session_ids: list[str] = Field(default_factory=list, max_length=2500)
    attendance_version: Optional[int] = Field(default=None, ge=0)
    actor: Optional[PublicationActor] = None
    language_limits: dict[str, Optional[str]] = Field(default_factory=dict, max_length=4)
    assignments: list[Assignment] = Field(default_factory=list, max_length=2500)
    credential: Optional[Credential] = None
    preview_id: Optional[UUID] = None
    base_version: int = Field(default=0, ge=0)
    confirmation_id: Optional[UUID] = None
    calendar: Optional[Calendar] = None
    scheduling_calendar: Optional[SchedulingCalendar] = None
    digest: str = ""
    source_year: Optional[int] = Field(default=None, ge=2000, le=2098)

    courses: list[DescribedCourse] = Field(default_factory=list, max_length=100)
    description: str = Field(default="", max_length=10000)
    action: str
    id: Optional[str] = None
    plan: Optional[Plan] = None
    workbook: Optional[str] = None
    assist_headers: bool = False
    resources: Optional[Resources] = None
    reviewed: list[ReviewRow] = Field(default_factory=list, max_length=300)
    corrections: list[RowCorrection] = Field(default_factory=list, max_length=2000)
    annual_decisions: dict[str, dict[int, AnnualDecision]] = Field(default_factory=dict)
    settlement_version: int = Field(default=0,ge=0)
    targets: dict[str, dict[int, int]] = Field(default_factory=dict)
    actuals: dict[str, Actual] = Field(default_factory=dict)


class WorkflowError(ValueError):
    """A workflow action did not meet its preconditions."""


class VersionConflict(WorkflowError):
    def __init__(self, record_id: str) -> None:
        super().__init__('This request conflicts with a saved revision. Open the latest version before continuing.')
        self.record_id = record_id


def eligible(name: str, course: str, skill: str) -> bool:
    return not qualification_issue(name, f"{course} {skill}")


class Scheduler:
    def solve(self, plan: Plan, rules: dict[str, Availability]) -> list[dict[str, object]]:
        if len({lesson.id for lesson in plan.lessons}) != len(plan.lessons):
            raise WorkflowError('Duplicate session IDs.')
        pending = [lesson.id for lesson in plan.lessons if not lesson.confirmed]
        if pending:
            raise WorkflowError('These sessions need confirmation before scheduling: ' + ', '.join(pending))
        model = cp_model.CpModel()
        resources: dict[tuple[str, str], list[cp_model.IntervalVar]] = {}
        choices: list[tuple[Lesson, Slot, cp_model.IntVar]] = []
        for lesson in plan.lessons:
            variables = []
            if len(lesson.slots) > 2000:
                raise WorkflowError(f'Too many options for {lesson.id}. Narrow the teacher or room list.')
            for slot in lesson.slots:
                rule = rules.get(teacher_key(slot.teacher))
                teacher = plan.teachers.get(slot.teacher)
                room = plan.rooms.get(slot.room)
                if slot.start.tzinfo or slot.end.tzinfo or slot.start.date() != slot.end.date():
                    raise WorkflowError('Use local start and end times on the same calendar day.')
                if (
                    not teacher or not room or (slot.end-slot.start).total_seconds() < lesson.ue*45*60
                    or not eligible(slot.teacher, lesson.qualification_title or lesson.course, lesson.skill) or room.capacity < lesson.size
                    or (rule and not permits_session(rule, slot.start.isoformat(), slot.end.isoformat()))
                    or slot.start.year not in teacher.annual_target
                    or not any(a <= slot.start < slot.end <= b for a, b in teacher.available)
                    or not any(a <= slot.start < slot.end <= b for a, b in room.available)
                    or (not lesson.holiday_exception and
                        (is_public_holiday(slot.start.date()) or slot.start.date().isoformat() in plan.holidays))
                ):
                    continue
                origin = datetime(1970, 1, 1)
                start, end = (int((t - origin).total_seconds()) for t in (slot.start, slot.end))
                chosen = model.new_bool_var(f'{lesson.id}-{len(variables)}')
                interval = model.new_optional_interval_var(start, end - start, end, chosen, lesson.id)
                for resource in [('teacher', slot.teacher), ('room', slot.room), ('course', lesson.course)]:
                    resources.setdefault(resource, []).append(interval)
                choices.append((lesson, slot, chosen))
                variables.append(chosen)
            if not variables:
                raise WorkflowError(f'No eligible time, teacher and room combination for {lesson.id}.')
            model.add_exactly_one(variables)
        for intervals in resources.values():
            model.add_no_overlap(intervals)
        deviations = []
        for name, teacher in plan.teachers.items():
            for year, target in teacher.annual_target.items():
                terms = [(lesson.ue, chosen) for lesson, slot, chosen in choices
                         if slot.teacher == name and slot.start.year == year]
                goal = target + teacher.opening_carry.get(year, 0)
                bound = sum(ue for ue, _ in terms) + abs(goal)
                deviation = model.new_int_var(0, bound, f'{name}-{year}-deviation')
                model.add_abs_equality(deviation, sum(ue * chosen for ue, chosen in terms) - goal)
                deviations.append(deviation)
        model.minimize(sum(deviations))
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 8
        solver.parameters.num_workers = 1
        status = solver.solve(model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise WorkflowError('No complete schedule was found. Check for conflicts or add more eligible times and resources.')
        return [
            dict(id=lesson.id, course=lesson.course, qualification_title=lesson.qualification_title or lesson.course, skill=lesson.skill, ue=lesson.ue,
                 **({'holiday_exception': True} if lesson.holiday_exception else {}),
                 qualification=checked_evidence(slot.teacher, (lesson.qualification_title or lesson.course)+' '+lesson.skill), **slot.model_dump(mode='json'))
            for lesson, slot, chosen in choices if solver.value(chosen)
        ]


class Workflow:
    def __init__(self, database: sqlite3.Connection) -> None:
        self.db = database
        self.db.execute('CREATE TABLE IF NOT EXISTS shared_tickets (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS school_years (year INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS school_archive (year INTEGER, version INTEGER, payload TEXT NOT NULL, PRIMARY KEY(year,version))')
        self.db.execute('CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')

        self.db.execute('CREATE TABLE IF NOT EXISTS qualification_records (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS teacher_details (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS teaching_limits (teacher TEXT, language TEXT, level TEXT, PRIMARY KEY (teacher,language))')
        self.db.execute('CREATE TABLE IF NOT EXISTS confirmations (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result_id TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS assignment_checks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')

    def execute(self, command: Command, *, reviewer: str = '') -> dict[str, object]:
        token = active_profiles.set(directory_with_evidence(self.db))
        try:
            if command.action in ('get_availability', 'save_availability'):
                if not command.actor or command.actor_role != 'teacher' or command.actor.id not in profiles() or (
                        command.id and command.id != command.actor.id):
                    raise WorkflowError('Only teachers can manage their own availability.')
                saving = command.action == 'save_availability'
                editing = command.availability is not None
                if (saving and not editing) or (editing and 'base_version' not in command.model_fields_set):
                    raise WorkflowError('Reload this form and submit the current version.')
                owner = command.actor.id
                if editing and (not saving or not isinstance(command.availability, TimeOff)):
                    preview = personal_calendar(self.db, owner, command.availability, command.base_version, preview=True)
                    affected = [{k: c[k] for k in ('plan','session','course','start','end','room','ue','reasons','new_conflict')}
                                for c in preview['conflicts'] if 'hours' in c['reasons']]
                    review = review_fingerprint([owner, preview['today'], preview['version'], preview['availability'], affected])
                    if not saving:
                        return dict(teacher=owner, hours_review=review, conflicts=affected, availability=preview['availability'])
                    if not command.hours_review and any(c['new_conflict'] for c in affected):
                        raise WorkflowError('Review the affected classes before saving your teaching hours.')
                    if command.hours_review and command.hours_review != review:
                        raise WorkflowError('The schedule changed. Review the affected classes again.')
                calendar = personal_calendar(self.db, owner, command.availability if saving else None,
                                             command.base_version)
                calendar['profile'] = self.teacher_profile(owner, int(calendar['today'][:4]))
                if calendar['conflicts']:
                    cover = Cover(self, command.staff_ids)
                    for conflict in calendar['conflicts']:
                        lesson = conflict.pop('lesson')
                        conflict['pending'] = cover.pending.get((conflict['plan'], conflict['session']))
                        conflict['substitutes'] = cover.options(conflict['plan'], lesson)
                return calendar
            if command.action in ('school_review','school_close','school_reopen'):
                return school_year(self,command)
            if command.action == 'publish' and command.assistant_choice is not None:
                result = self.publish_choice(command)
            elif command.action in ('ticket_create','ticket_list','ticket_reply','ticket_decide'):
                result = tickets(self,command)
            elif command.action in ('schedule_workbook', 'review_and_solve', 'publish') or (command.action == 'describe' and command.preview_id):
                result = self.confirm(command, reviewer)
            else:
                result = self._execute(command, reviewer)
            if command.action in ('publish','cancel_sessions','cancel_published_sessions','change_sessions',
                                  'ticket_decide','correct_attendance','settle'):
                guard_closed_years(self.db)
            return result
        finally:
            active_profiles.reset(token)

    def teacher_profile(self, teacher: str, year: int) -> dict:
        """Return the signed-in teacher's effective limits and their own annual totals only."""
        directory = profiles()[teacher]
        levels = {}
        for language in directory['languages']:
            levels[language] = next((level for level in reversed(LEVELS)
                                     if not qualification_issue(teacher, f'{language} {level}')), None)
        school = School()
        school.read(self.db)
        totals = {year: dict(planned=0, actual=0)}
        now = datetime.now(timezone.utc)
        for payload, in self.db.execute("SELECT payload FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled')"):
            for row in synchronize_attendance(json.loads(payload), now)['attendance']:
                if row['teacher'] != teacher:
                    continue
                total = totals.setdefault(row['year'], dict(planned=0, actual=0))
                for key in ('planned','actual'):
                    total[key] += row[key]
        return dict(name=directory['name'], levels=levels,
                    years=[dict(year=y, target=school.target((teacher,y)), **totals[y]) for y in sorted(totals)])

    def publish_choice(self, command: Command) -> dict:
        """Re-solve and commit a single administrator-selected option in the current write transaction."""
        choice = command.assistant_choice
        if not command.actor or command.actor_role != 'admin':
            raise WorkflowError("Sign in as an administrator to publish.")
        if not command.confirmation_id or command.id or not choice.conditions.interactive:
            raise WorkflowError("Choose a displayed schedule and confirm publication.")
        receipt = "assistant:" + str(command.confirmation_id)
        scope = [command.actor.id, choice.option_id, choice.conditions.model_dump(mode="json")]
        fingerprint = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        prior = self.db.execute("SELECT fingerprint,result_id FROM confirmations WHERE id=?", (receipt,)).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise VersionConflict(prior[1])
            return self.get(prior[1])

        school = School()
        school.read(self.db)
        # Reuse this connection's snapshot. Never trust a client-supplied course,
        # teacher, time or workload as proof of availability.
        result = find_options(choice.conditions, choice.calendar, school_bookings(school), school)
        option = next((o for o in result["options"] if not o["blockers"] and
                       o.get("option_id") == choice.option_id), None)
        if not option:
            raise WorkflowError("That option is no longer available. Nothing was published.")
        course = DescribedCourse.model_validate(option["courses"][0])
        # Persist the directory key so renames do not orphan the new booking.
        course.teacher = teacher_key(course.teacher)
        record = self.confirm(Command(action="describe", preview_id=command.confirmation_id,
                                      courses=[course], description=course.title), "")
        row = RowCorrection(**course.model_dump(), sheet="Course request", row=1,
                            language=choice.conditions.language, level=choice.conditions.level,
                            evidence="Dates, teacher, room and UE confirmed in Assistant.")
        draft = self.confirm(Command(action="schedule_workbook", id=record["id"],
                                     base_version=record["version"], corrections=[row]), "")
        start, end = course.time.split("-")
        expected = [(f"{day}T{start}:00", f"{day}T{end}:00", teacher_key(course.teacher),
                     course.room, course.ue, course.title) for day in sorted(course.dates)]
        solved = sorted((s["start"], s["end"], teacher_key(s["teacher"]), s["room"], s["ue"], s["course"])
                        for s in draft["sessions"])
        if solved != expected:
            raise WorkflowError("That option is no longer available. Nothing was published.")
        published = self.confirm(Command(action="publish", id=draft["id"], actor=command.actor,
                                         base_version=draft["source"]["version"]), "")
        self.db.execute("INSERT INTO confirmations VALUES (?,?,?)", (receipt, fingerprint, published["id"]))
        return published

    def confirm(self, command: Command, reviewer: str) -> dict:
        # main() holds BEGIN IMMEDIATE across lookup, validation, mutation and receipt.
        fingerprint = hashlib.sha256(command.model_dump_json(exclude={'confirmation_id','calendar','digest','scheduling_calendar'}).encode()).hexdigest()
        if command.scheduling_calendar is not None:
            snapshot = command.scheduling_calendar
            fingerprint = hashlib.sha256(json.dumps([fingerprint, snapshot.rooms, sorted(snapshot.closures)], default=str).encode()).hexdigest()
        key = str(command.confirmation_id or fingerprint)
        prior = self.db.execute('SELECT fingerprint,result_id FROM confirmations WHERE id=?',(key,)).fetchone()
        if prior:
            result = self.get(prior[1])
            if prior[0] != fingerprint:
                raise VersionConflict(result.get('source',{}).get('id') or result['id'])
            return self._execute(Command(action='get',id=result['id']), reviewer)
        source = None
        if command.action == 'describe':
            if command.base_version or self.db.execute('SELECT 1 FROM plans WHERE id=?',(str(command.preview_id),)).fetchone():
                raise VersionConflict(str(command.preview_id))
        elif command.action == 'publish':
            draft = self.get(command.id)
            source_id = draft.get('source',{}).get('id')
            if source_id:
                source = self.get(source_id)
                if 'base_version' in command.model_fields_set and command.base_version != draft.get('source',{}).get('version',0):
                    raise VersionConflict(source.get('latest_draft',draft['id']))
                if source.get('origin')=='calendar' and source['version']!=draft['source'].get('version'):
                    raise VersionConflict(source['id'])
                if source.get('latest_draft', draft['id']) != draft['id']:
                    raise VersionConflict(source['latest_draft'])
        else:
            source = self.get(command.id)
            if source.get('version',0) != command.base_version:
                raise VersionConflict(source['id'])
            if source.get('latest_draft') and self.get(source['latest_draft'])['status'] in ('published','settled'):
                raise VersionConflict(source['latest_draft'])
        if source and 'latest_draft' not in source and 'version' not in source:
            # Existing installations can already have a published child for this import.
            published = self.db.execute(
                "SELECT id FROM plans WHERE json_extract(payload,'$.source.id')=? "
                "AND json_extract(payload,'$.status') IN ('published','settled') LIMIT 1",
                (source['id'],)).fetchone()
            if published:
                raise VersionConflict(published[0])
        if command.action == 'describe':
            # Recompute occupied intervals from the submitted sessions. Missing
            # resources stay pending in the review queue.
            intervals = []
            for index, course in enumerate(command.courses,1):
                if not course.time:
                    continue
                match = TIME_RANGE.fullmatch(course.time)
                if not match:
                    raise WorkflowError('Confirm the course start and end times.')
                for day in course.dates:
                    start, end = (datetime.combine(day,datetime.strptime(t,'%H:%M').time()) for t in match.groups())
                    if end <= start:
                        raise WorkflowError('End time must be after start time.')
                    intervals.append(Session(f'{index}/{day}',course.title,course.teacher,course.room,
                                             start,end,course.ue,course.title))
            WorkbookScheduler.check_conflicts(intervals)
        result = self._execute(command, reviewer)
        if command.action in ('schedule_workbook','review_and_solve'):
            source['version'] = command.base_version + 1
            source['latest_draft'] = result['id']
            source['corrections'] = [c.model_dump(mode='json') for c in command.corrections]
            self.db.execute('UPDATE plans SET payload=? WHERE id=?',(json.dumps(source),source['id']))
            result['source']['version'] = source['version']
            self.db.execute('UPDATE plans SET payload=? WHERE id=?',(json.dumps(result),result['id']))
        elif command.action == 'publish' and source and 'latest_draft' not in source:
            source['latest_draft'] = result['id']
            self.db.execute('UPDATE plans SET payload=? WHERE id=?',(json.dumps(source),source['id']))
        self.db.execute('INSERT INTO confirmations VALUES (?,?,?)',(key,fingerprint,result['id']))
        return result

    def annual_review(self, command: Command) -> dict:
        old = self.get(command.id)
        year = command.source_year
        if not year:
            raise WorkflowError('Select a baseline year.')
        if command.action == 'renew_sections':
            record_id = str(uuid5(NAMESPACE_URL,f"renewal/{old['id']}/{year}"))
            saved = self.db.execute('SELECT payload FROM plans WHERE id=?',(record_id,)).fetchone()
            stored = json.loads(saved[0]) if saved else {}
            return dict(sections=baseline_sections(old,year),calendar=stored.get('calendar'),
                        existing=[dict(id=s['id'],title=s['course'],section=section_id(s),day=s['start'][:10])
                                  for s in old['sessions'] if int(s['start'][:4])==year+1])
        if not command.calendar:
            raise WorkflowError('Enter the confirmed target-year calendar and course rules.')
        review = proposal(old,year,command.calendar)
        saved = self.db.execute('SELECT payload FROM plans WHERE id=?',(review['id'],)).fetchone()
        prior = json.loads(saved[0]) if saved else {}
        version = prior.get('version',0)
        existing_rows = prior.get('sheets',[{'courses':[]}])[0]['courses']
        def indexed(rows: list) -> dict:
            return {(r['section'],r['dates'][0]):r for r in rows}
        before = indexed(existing_rows)
        after = indexed(review['sheets'][0]['courses'])
        overrides = {r['row']:r for r in prior.get('corrections',[])}
        corrections = []
        changes = []
        def values(row: dict, correction: dict, calendar: dict) -> dict:
            dates = correction.get('dates',row['dates'])
            teacher = correction.get('teacher') or row['teacher']
            room = correction.get('room') or row['room']
            issues = [issue for day in dates for issue in restrictions(calendar,day,teacher,room)]
            return dict(dates=dates,teacher=teacher,room=room,time=correction.get('time') or row['period'],
                        ue=correction.get('ue',row['ue'][0])*len(dates),title=row['title'],issues=issues)
        for key in sorted(before.keys() | after.keys()):
            previous, current = before.get(key), after.get(key)
            correction = overrides.get(previous['row'],{}) if previous else {}
            past = values(previous,correction,prior['calendar']) if previous else None
            applied = dict(correction)
            if current and previous and applied:
                # Rebase only changed rule fields; keep the session's independent approvals.
                for field, attr in [('teacher','teacher'),('room','room'),('time','period')]:
                    if current[attr] != previous[attr]:
                        applied[field] = current[attr]
                if current['ue'] != previous['ue'] and applied['dates']:
                    applied['ue'] = current['suggestions']['units']
            future = values(current,applied,review['calendar']) if current else None
            if current and future and applied:
                # Display approved resource substitutions in the impact preview;
                # retain the original row values and correction separately for audit.
                current['effective']=future
            if future and future['issues']:
                current['renewal_issues']=future['issues']
                current['disposition']='Needs review'
            if past!=future:
                changes.append(dict(section=key[0],date=key[1],before=past,after=future))
            if current and applied:
                corrections.append(dict(applied,row=current['row']))
        published_id = prior.get('latest_draft')
        published = self.get(published_id) if published_id else {}
        immutable = published.get('status') in ('published','settled')
        pinned_issues = []
        for session in review['existing_sessions']:
            day=session['start'][:10]
            problems=restrictions(review['calendar'],day,session['teacher'],session['room'])
            if day in review['calendar']['closed'] and not any(
                r['section']==section_id(session) and day in r['include'] for r in review['calendar']['rules']):
                problems.append('Published session on a closure date.')
            if problems:
                pinned_issues.append(dict(session=session['id'],date=day,issues=problems))
        if command.action=='renew_preview':
            return dict(id=review['id'],version=version,digest=review['sha256'],changes=changes,
                        rows=review['sheets'][0]['courses'],existing=review['existing_sessions'],
                        published_id=published_id if immutable else None,pinned_issues=pinned_issues)
        if command.digest!=review['sha256'] or command.base_version!=version:
            raise VersionConflict(prior.get('latest_draft') or review['id'])
        if command.action=='renew_change':
            requests=[]
            if immutable and changes:
                requests.append((published_id,changes,[]))
            if pinned_issues:
                requests.append((old['id'],[],pinned_issues))
            if not requests:
                raise WorkflowError('No published sessions require a change.')
            self.db.execute('CREATE TABLE IF NOT EXISTS plan_changes (id TEXT PRIMARY KEY, plan_id TEXT, payload TEXT)')
            records=[]
            for target,impact,existing in requests:
                key=str(uuid5(NAMESPACE_URL,f"{target}/{review['sha256']}/{version}"))
                record=dict(id=key,plan_id=target,status='pending',calendar_source=command.calendar.source,
                            baseline_id=old['id'],version=version,changes=impact,existing=existing)
                self.db.execute('INSERT OR IGNORE INTO plan_changes VALUES (?,?,?)',(key,target,json.dumps(record)))
                records.append(record)
            return records[0] | {'request_ids':[r['id'] for r in records]}
        if prior and prior['sha256']==review['sha256']:
            return dict(**prior,review_rows=WorkbookScheduler().rows(prior))
        if immutable:
            raise WorkflowError('The annual plan is published. Submit the affected sessions to Change.')
        review.update(version=version+1,corrections=corrections)
        if prior.get('latest_draft'):
            review['latest_draft']=prior['latest_draft']
        review['calendar_history']=[*prior.get('calendar_history',[]),
            dict(version=version+1,source=command.calendar.source,digest=review['sha256'],changes=changes)]
        self.db.execute('INSERT OR REPLACE INTO plans VALUES (?,?)',(review['id'],json.dumps(review)))
        return dict(**review,review_rows=WorkbookScheduler().rows(review))

    def _execute(self, command: Command, reviewer: str) -> dict[str, object]:
        if command.action == 'change_sessions':
            if not command.actor or not command.changes:
                raise WorkflowError('Select sessions and sign in to confirm the change.')
            return change_sessions(self.db, command.changes, command.actor.model_dump(), datetime.now(timezone.utc))
        if command.action == 'save_teacher':
            info = command.teacher_details
            if not command.actor or not info or not command.id or not re.fullmatch('[a-z][a-z0-9]{0,80}',command.id):
                raise WorkflowError('Sign in and select a valid teacher.')
            key = command.id
            if (not info.firstName.strip() or not info.lastName.strip() or not set(info.preferredDays)<=set(range(7))
                    or not set(info.languages)<=set(LANGUAGES)):
                raise WorkflowError('Check the name, languages and preferred days.')
            old = profiles().get(key,{}).get('details',{})
            if old.get('revision',0) != info.revision:
                raise WorkflowError('This teacher changed in another window. Reload before editing.')
            name = (info.firstName.strip()+' '+info.lastName.strip()).casefold()
            if any(k != key and name in (k, profile['name'].casefold(), *profile.get('aliases',[]))
                   for k,profile in profiles().items()):
                raise WorkflowError('This name is already in use. Add a distinguishing name.')
            info.revision += 1
            saved = dict(info.model_dump(), aliases=list(set(old.get('aliases',[])) |
                         ({profiles()[key]['name'].casefold()} if key in profiles() else set())))
            self.db.execute('INSERT OR REPLACE INTO teacher_details VALUES (?,?)',(key,json.dumps(saved)))
            if not command.language_limits:
                return directory_with_evidence(self.db)[key]
        if command.action in ('set_language_limits','save_teacher'):
            if not command.id or not command.id.strip() or not command.language_limits:
                raise WorkflowError('Select a teacher and language.')
            key = teacher_key(command.id)
            for language, level in command.language_limits.items():
                if language not in LANGUAGES or (level is not None and level not in LEVELS):
                    raise WorkflowError('Choose a valid language and CEFR level.')
            self.db.executemany('INSERT OR REPLACE INTO teaching_limits VALUES (?,?,?)',
                                [(key, language, level) for language, level in command.language_limits.items()])
            return directory_with_evidence(self.db)[key]
        if command.action == 'record_credential' and command.credential:
            c = command.credential
            ref = urlsplit(c.source)
            if not reviewer or not c.teacher.strip() or c.language not in LANGUAGES or c.level not in LEVELS:
                raise WorkflowError('An authorized reviewer, teacher, language and level are required.')
            if ref.scheme != 'https' or not ref.hostname or not (ref.path.strip('/') or ref.query) or ref.username or ref.password:
                raise WorkflowError('Enter an HTTPS reference to the specific credential document.')
            record = dict(id=str(uuid4()), kind='manual', teacher=teacher_key(c.teacher), language=c.language,
                          level=c.level, source=c.source, confirmed_by=reviewer, confirmed_at=datetime.now(timezone.utc).isoformat())
            self.db.execute('INSERT INTO qualification_records VALUES (?,?)',(record['id'],json.dumps(record)))
            return record
        if command.action in ('create_assignment','approve_substitution') and command.assignments:
            results = [dict(**item.model_dump(), qualification=item.checked()) for item in command.assignments]
            if len({item.id for item in command.assignments}) != len(results):
                raise WorkflowError('Duplicate assignment.')
            for entry in results:
                key = command.action + '/' + entry['id']
                stored = self.db.execute('SELECT payload FROM assignment_checks WHERE id=?',(key,)).fetchone()
                if stored and json.loads(stored[0]) != entry:
                    raise WorkflowError('Assignment changed. Refresh before submitting.')
                self.db.execute('INSERT OR IGNORE INTO assignment_checks VALUES (?,?)',(key,json.dumps(entry)))
            return {'assignments': results}
        if command.action in ('renew_sections','renew_preview','renew_adopt','renew_change'):
            return self.annual_review(command)
        if command.action=='plan_changes':
            exists=self.db.execute("SELECT 1 FROM sqlite_master WHERE name='plan_changes'").fetchone()
            return {'changes':[json.loads(row[0]) for row in self.db.execute('SELECT payload FROM plan_changes ORDER BY rowid DESC')] if exists else []}
        if command.action == 'profiles':
            return {"profiles": profiles()}
        if command.action == 'renew' and command.source_year:
            old = self.get(command.id)
            if old['status'] not in ('published', 'settled'):
                raise WorkflowError('Choose a published or finalized baseline plan.')
            # Keep section identity even when two parallel classes have the same title.
            groups = {}
            baseline_dates = {}
            for item in old['sessions']:
                day = datetime.fromisoformat(item['start'])
                if day.year != command.source_year:
                    continue
                end = datetime.fromisoformat(item['end'])
                anchor = day.date().replace(day=min(day.day, 28)) if day.month == 2 and day.day == 29 else day.date()
                target = anchor.replace(year=anchor.year + 1)
                target += timedelta(days=(day.weekday() - target.weekday() + 3) % 7 - 3)
                if target.year != command.source_year + 1:
                    target += timedelta(days=7 if target.year <= command.source_year else -7)
                group = (item['id'].rsplit('/',1)[0], item['course'], item['teacher'], item['room'], day.strftime('%H:%M')+'-'+end.strftime('%H:%M'), item['ue'])
                groups.setdefault(group, []).append(target.isoformat())
                baseline_dates.setdefault(group, []).append(day.date().isoformat())
            if not groups:
                raise WorkflowError('No baseline sessions in the selected year.')
            command.courses = [DescribedCourse(title=g[1], teacher=g[2],room=g[3],time=g[4],ue=g[5],dates=days) for g,days in groups.items()]
            command.description = f"Renewal from {command.id}, {command.source_year} to {command.source_year+1}"
        if command.action in ('renew','describe') and command.courses and command.description.strip():
            courses = []
            for index, course in enumerate(command.courses, 1):
                if len(set(course.dates)) != len(course.dates):
                    raise WorkflowError(f'Course {index} has duplicate dates.')
                dates = sorted(day.isoformat() for day in course.dates)
                years = sorted({day.year for day in course.dates})
                courses.append(dict(title=course.title, row=index, teacher=course.teacher, room=course.room,
                                    period=course.time, dates=dates, years=years, issues=[],
                                    ue=WorkbookScheduler.annual(dates, course.ue, years),
                                    suggestions=dict(units=course.ue)))
            fingerprint = hashlib.sha256(command.model_dump_json(exclude={'confirmation_id','calendar','digest','scheduling_calendar'}).encode()).hexdigest()
            if not command.preview_id:
                fingerprint = hashlib.sha256(command.model_dump_json(exclude={'confirmation_id','base_version','preview_id','calendar','digest','scheduling_calendar'}).encode()).hexdigest()
            identifier = str(command.preview_id or uuid5(NAMESPACE_URL, 'planbar-preview:'+str(command.confirmation_id or fingerprint)))
            existing = self.db.execute('SELECT payload FROM plans WHERE id=?',(identifier,)).fetchone()
            if existing:
                record = json.loads(existing[0])
                if record.get('fingerprint') != fingerprint:
                    raise VersionConflict(identifier)
                return dict(**record, review_rows=WorkbookScheduler().rows(record))
            if command.action == 'renew':
                for course, old_dates in zip(courses, baseline_dates.values()):
                    course['baseline_dates'] = old_dates
            imported = dict(id=identifier, version=0, fingerprint=fingerprint, status='review', origin='renewal' if command.action == 'renew' else 'description', description=command.description,
                            sha256=hashlib.sha256(command.description.encode()).hexdigest(),
                            sheets=[dict(sheet='Course request', courses=courses, summaries=[], issues=[])])
            self.db.execute('INSERT INTO plans VALUES (?, ?)', (imported['id'], json.dumps(imported)))
            return dict(**imported, review_rows=WorkbookScheduler().rows(imported))
        if command.action == 'import' and command.workbook:
            content = b64decode(command.workbook, validate=True)
            imported = dict(id=str(uuid4()), status='review',
                            sha256=hashlib.sha256(content).hexdigest(),
                            sheets=WorkbookPreview(command.assist_headers).read(BytesIO(content)))
            self.db.execute('INSERT INTO plans VALUES (?, ?)', (imported['id'], json.dumps(imported, default=str)))
            return dict(**imported, review_rows=WorkbookScheduler().rows(imported))
        if command.action == 'schedule_workbook':
            imported = self.get(command.id)
            if imported.get('origin')=='renewal':
                raise WorkflowError('Confirm the target-year calendar from the published baseline before scheduling.')
            if imported['status'] != 'review':
                raise WorkflowError('Choose an imported workbook.')
            return self.from_workbook(imported, command)
        if command.action == 'review_and_solve' and command.resources and command.reviewed:
            imported = self.get(command.id)
            if imported.get('origin')=='renewal':
                raise WorkflowError('Confirm the target-year calendar from the published baseline before scheduling.')
            if imported['status'] != 'review':
                raise WorkflowError('Choose an imported workbook.')
            if imported.get('origin')=='calendar':
                raise WorkflowError('Use the annual review to confirm these sessions.')
            return self.from_review(imported, command)
        if command.action == 'solve' and command.plan:
            for lesson in command.plan.lessons:
                lesson.qualification_title = lesson.course
            sessions = Scheduler().solve(command.plan, calendars(self.db))
            state = dict(id=str(uuid4()), status='draft', sessions=sessions,
                         teachers=command.plan.model_dump(mode='json')['teachers'])
            self.db.execute('INSERT INTO plans VALUES (?, ?)', (state['id'], json.dumps(state)))
            return state
        if command.action == 'cancel_published_sessions':
            if command.actor is None or not command.cancellations:
                raise WorkflowError('A signed-in administrator must select sessions to cancel.')
            if command.changes:
                expected = {(c.plan,c.session):c for c in command.changes}
                if set(expected) != {(k,i) for k,ids in command.cancellations.items() for i in ids}:
                    raise WorkflowError('Reopen the request to check all selected sessions.')
                for identifier, ids in command.cancellations.items():
                    plan = self.get(identifier)
                    for item in plan['sessions']:
                        if item['id'] not in ids:
                            continue
                        prior = expected[identifier,item['id']]
                        if (item['start'] != prior.expected_start or teacher_key(item['teacher']) != prior.expected_teacher
                                or item['id'] in plan.get('actuals',{})):
                            raise WorkflowError('This session has changed. Check the schedule and submit a new request.')
            results = [self._execute(Command(action='cancel_sessions',id=identifier,session_ids=ids,actor=command.actor),reviewer)
                       for identifier, ids in command.cancellations.items()]
            return dict(plans=results)
        if command.action == 'recent_plans':
            recent = []
            for identifier, payload in self.db.execute(
                    "SELECT id,payload FROM plans WHERE json_extract(payload,'$.status') IN ('draft','published','settled') "
                    "ORDER BY rowid DESC LIMIT 50"):
                record = json.loads(payload)
                sessions = record.get('sessions',[])
                courses = list(dict.fromkeys(item['course'] for item in sessions))
                pending = record.get('source',{}).get('pending',[])
                title = courses[0] if courses else (pending[0]['title'] if pending else 'Course review')
                recent.append(dict(id=identifier,title=title,other_titles=max(0,len(courses)-1),
                                   status=record['status'],count=len(sessions),
                                   start=min((s['start'][:10] for s in sessions),default='')))
            return dict(plans=recent)
        if command.action == 'published_calendar':
            cover = Cover(self, command.staff_ids) if command.actor_role == 'teacher' else None
            identifiers = self.db.execute("SELECT id FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled') ORDER BY rowid").fetchall()
            plans = []
            transitions = []
            coverage = []
            viewer = command.actor.id if cover and command.actor else None
            if cover and not viewer:
                raise WorkflowError('Sign in to view your timetable.')
            for (identifier,) in identifiers:
                saved = self.get(identifier)
                entries = []
                handed_over = {change['before']['id'] for change in saved.get('changes', [])
                               if viewer and change.get('before', {}).get('teacher')
                               and teacher_key(change['before']['teacher']) == viewer}
                for session in saved['sessions']:
                    actual = saved.get('actuals', {}).get(session['id'])
                    language, level = requirement(session.get('qualification_title') or session['course'])
                    group = session['id'].rsplit('/', 1)[0] if saved.get('mode') == 'workbook' else session['id']
                    start, end, teacher = effective(session, actual or {})
                    entries.append(dict(session, course_key=group, teacher_id=teacher_key(teacher),
                        planned_teacher_id=teacher_key(session['teacher']), original_teacher_id=teacher_key(session.get('original_teacher',session['teacher'])),
                        effective_start=start.isoformat(), effective_end=end.isoformat(), effective_teacher=teacher,
                        language=language, level=level, status=actual['status'] if actual else 'scheduled',
                        actual_ue=actual['ue'] if actual else 0, actual_year=int(actual['date'][:4]) if actual else None))
                    entry = entries[-1]
                    if viewer and entry['teacher_id'] != viewer:
                        if viewer not in (entry['original_teacher_id'],entry['planned_teacher_id']) and session['id'] not in handed_over:
                            continue
                        # A timetable notice has no assignment identifiers, UE, teacher records or actions.
                        coverage.append(dict(course=session['course'], start=start.isoformat(), end=end.isoformat(),
                                             room=session['room'], status=entry['status'],
                                             covered_by=profiles().get(entry['teacher_id'],{}).get('name','Substitute')))
                    if not actual:
                        transitions.append(end_in_utc(session['end']).isoformat())
                attendance = saved.get('attendance', [])
                if command.actor_role=='teacher' and command.actor:
                    entries = [e for e in entries if e['teacher_id']==command.actor.id]
                    if cover:
                        for entry in entries:
                            if entry['status'] == 'scheduled':
                                entry['substitutes'] = [t['id'] for t in cover.options(identifier, entry)]
                    attendance = [r for r in attendance if r['teacher']==command.actor.id]
                    if not entries:
                        continue
                plans.append(dict(id=identifier, status=saved['status'], publication=saved.get('publication'),
                                  sessions=entries, attendance=attendance))
            return dict(plans=plans, coverage=coverage, resources=dict(rooms=DEFAULT_ROOMS, holidays=dashboard_holidays()),
                        today=datetime.now(TEACHING_ZONE).date().isoformat(),
                        next_transition=min(transitions) if transitions else None)
        state = self.get(command.id)
        if command.action == 'get':
            if state['status'] == 'review':
                return dict(**state, review_rows=WorkbookScheduler().rows(state))
            return state
        if command.action == 'publish' and state['status'] == 'draft':
            if any(state.get('source', {}).get(key) for key in ('pending', 'unmapped_sheets')):
                raise WorkflowError('This workbook still has pending rows or unmapped sheets. Complete the review before publishing.')
            if not state['sessions']:
                raise WorkflowError('There are no sessions to publish.')
            source = state.get('source', {})
            approved = {f"{r['sheet']}!{r['row']}": r for r in source.get('approved', [])}
            origin = self.get(source['id']).get('origin') if source.get('id') else None
            for session in state['sessions']:
                key = session['id'].rsplit('/',1)[0]
                row = approved.get(key, {})
                day = date.fromisoformat(session['start'][:10])
                if is_public_holiday(day) and not session.get('holiday_exception'):
                    raise WorkflowError(f'{day} is closed. Review the session dates before publishing.')
                if origin in ('description','renewal') and not (row.get('evidence') or '').strip():
                    raise WorkflowError(f'{key}: missing confirmation for dates and resource availability. Reopen the source review.')
                if state.get('mode') != 'workbook' and not eligible(session['teacher'],session.get('qualification_title') or session['course'],session.get('skill','')):
                    raise WorkflowError('Qualification check failed for '+session['teacher']+'.')
                if state.get('mode') == 'workbook':
                    warning = qualification_issue(session['teacher'], session.get('qualification_title') or session['course'])
                    if warning:
                        raise WorkflowError(f'{key}: {warning} Reopen the source review.')
            if source.get('id'):
                verify_sessions(self.get(source['id']),state['sessions'])
            WorkbookScheduler.check_conflicts([
                Session(id=item['id'],course=item['course'],teacher=item['teacher'],room=item['room'],
                        start=datetime.fromisoformat(item['start']),end=datetime.fromisoformat(item['end']),
                        ue=item['ue'],qualification_title=item.get('qualification_title',item['course']))
                for item in state['sessions']])
            for session in state['sessions']:
                start, end, _ = effective(session,{})
                if (end-start).total_seconds() < session['ue']*45*60:
                    raise WorkflowError('The time slot is too short for the scheduled UE. Review '+session['course']+'.')
            rules = calendars(self.db)
            for lesson in state['sessions']:
                require_available(rules, lesson['teacher'], lesson['start'], lesson['end'])
            check_bookings(self.db, [state])
            state['status'] = 'published'
            if command.actor:
                state['publication'] = dict(actor=command.actor.model_dump(), at=datetime.now(timezone.utc).isoformat())
        elif command.action == 'cancel_sessions' and state['status'] in ('published', 'settled'):
            if command.actor is None:
                raise WorkflowError('A signed-in administrator must cancel sessions.')
            if not command.session_ids:
                raise WorkflowError('Select at least one session to cancel.')
            selected = set(command.session_ids)
            known = {session['id'] for session in state['sessions']}
            if not selected <= known:
                raise WorkflowError('A selected session does not belong to this plan.')
            if command.attendance_version is not None and command.attendance_version != state.get('attendance_version', 0):
                raise VersionConflict(state['id'])
            actuals = dict(state.get('actuals', {}))
            changed = False
            affected = set()
            for session in state['sessions']:
                if session['id'] not in selected or actuals.get(session['id'], {}).get('status') == 'cancelled':
                    continue
                prior = actuals.get(session['id'], {})
                affected.add((teacher_key(prior.get('teacher', session['teacher'])), int(prior.get('date', session['start'])[:4])))
                actuals[session['id']] = dict(status='cancelled', date=prior.get('date', session['start'][:10]),
                    teacher=prior.get('teacher', session['teacher']), ue=0, qualification=None,
                    cancelled_by=command.actor.model_dump() if command.actor else None,
                    cancelled_at=datetime.now(timezone.utc).isoformat())
                changed = True
            if changed:
                if state.get('settlement'):
                    state.setdefault('settlement_history', []).append(dict(version=state.get('settlement_version', 0),
                        settlement=deepcopy(state['settlement']), actuals=deepcopy(state.get('actuals', {}))))
                    for row in state['settlement']:
                        if (row['teacher'], row['year']) in affected:
                            row['actual'] = sum(a['ue'] for a in actuals.values() if a['status'] == 'completed' and
                                teacher_key(a['teacher']) == row['teacher'] and int(a['date'][:4]) == row['year'])
                            row.update(carry=None, carry_rule='', status='pending')
                    state['settlement_version'] = state.get('settlement_version', 0) + 1
                state.update(status='published', actuals=actuals, attendance_version=state.get('attendance_version', 0)+1)
        elif command.action == 'correct_attendance' and state['status'] == 'published':
            if not command.actor or not command.actuals or state.get('settlement_version'):
                raise WorkflowError('Select changed sessions in a published schedule before reconciliation.')
            if command.attendance_version != state.get('attendance_version',0):
                raise VersionConflict(state['id'])
            sessions = {s['id']:s for s in state['sessions']}
            now = datetime.now(timezone.utc)
            for key, record in command.actuals.items():
                if key not in sessions:
                    raise WorkflowError('This session does not belong to this schedule.')
                item = sessions[key]
                if record.status == 'cancelled':
                    if record.ue:
                        raise WorkflowError('Cancelled sessions must have zero UE.')
                    record.teacher, record.date, record.qualification = item['teacher'], item['start'][:10], None
                elif record.status == 'completed' and record.ue > 0:
                    actual_end = effective(item,record.model_dump())[1]
                    if end_in_utc(actual_end.isoformat()) > now or end_in_utc(item['end']) > now:
                        raise WorkflowError('A session can only be completed after its end time.')
                    title = item.get('qualification_title') or item['course']
                    if state.get('mode') != 'workbook':
                        title += ' '+item.get('skill','')
                    record.qualification = checked_evidence(record.teacher, title)
                else:
                    raise WorkflowError('Completed sessions must have positive UE.')
                state.setdefault('actuals',{})[key] = dict(record.model_dump(), corrected_by=command.actor.model_dump(),
                                                            corrected_at=now.isoformat())
            check_bookings(self.db,[state],{(state['id'],key) for key in command.actuals})
            state['attendance_version'] = state.get('attendance_version',0)+1
        elif command.action == 'settle' and state['status'] == 'published':
            if command.attendance_version is not None and command.attendance_version != state.get('attendance_version', 0):
                raise VersionConflict(state['id'])
            if any(state.get('source', {}).get(key) for key in ('pending', 'unmapped_sheets')):
                raise WorkflowError('Complete the workbook review before finalizing annual UE.')
            if state.get('settlement_version',0) != command.settlement_version:
                raise VersionConflict(state['id'])
            source = state.get('source',{})
            comparison = workbook_comparison(self.get(source['id'])) if source.get('id') else []
            try:
                annual = reconcile(state,command.actuals,command.annual_decisions,comparison)
            except ValueError as exc:
                raise WorkflowError(str(exc)) from exc
            records = {key:actual.model_dump() for key,actual in command.actuals.items()}
            now = datetime.now(timezone.utc)
            for item in state['sessions']:
                record = records[item['id']]
                if record['status'] == 'completed' and (end_in_utc(item['end']) > now or
                        end_in_utc(effective(item,record)[1].isoformat()) > now):
                    raise WorkflowError('A session can only be completed after its end time.')
            same_attendance = set(records) == set(state.get('actuals', {})) and all(
                all(record.get(field) == state['actuals'][key].get(field) for field in ('teacher','date','status','ue'))
                for key, record in records.items())
            changed = set()
            for key, record in records.items():
                prior = state.get('actuals',{}).get(key,{})
                if all(record[field] == prior.get(field) for field in ('teacher','date','status','ue')):
                    records[key] = dict(prior, **record)
                else:
                    changed.add((state['id'],key))
            if changed:
                check_bookings(self.db,[dict(state,actuals=records)],changed)
                state['attendance_version'] = state.get('attendance_version',0)+1
            if command.annual_decisions and not same_attendance:
                raise WorkflowError('Save updated actual sessions before confirming annual figures.')
            prior_rows = {(r['teacher'],r['year']):r for r in state.get('settlement',[])}
            proposed = {(teacher_key(name),year):value for name,years in command.targets.items()
                        for year,value in years.items()}
            for row in annual:
                key = (row['teacher'],row['year'])
                prior = prior_rows.get(key)
                row['proposed_target'] = proposed.get(key,(prior or {}).get('proposed_target'))
                if prior and row['year'] not in command.annual_decisions.get(row['teacher'],{}):
                    for field in ('target','target_source','remaining_to_plan'):
                        row[field] = prior[field]
                    if same_attendance:
                        for field in ('carry','carry_rule','status'):
                            row[field] = prior[field]
            if prior_rows and state.get('actuals') != records:
                state.setdefault('settlement_history',[]).append(dict(version=state['settlement_version'],
                    settlement=state['settlement'],actuals=state['actuals']))
            state.update(settlement=annual, workbook_comparison=comparison, actuals=records,
                         settlement_version=command.settlement_version+1)
            if all(row['status']=='confirmed' for row in annual):
                state['status'] = 'settled'
        else:
            raise WorkflowError('This action is unavailable in the current plan status.')
        state = synchronize_attendance(state, datetime.now(timezone.utc))
        self.db.execute('UPDATE plans SET payload=? WHERE id=?', (json.dumps(state), command.id))
        return state

    def get(self, plan_id: Optional[str]) -> dict:
        row = self.db.execute('SELECT payload FROM plans WHERE id=?', (plan_id,)).fetchone()
        if not row:
            raise WorkflowError('Plan or import record not found.')
        original = json.loads(row[0])
        state = synchronize_attendance(original, datetime.now(timezone.utc))
        if state != original:
            self.db.execute('UPDATE plans SET payload=? WHERE id=?', (json.dumps(state), plan_id))
        return state

    def from_workbook(self, imported: dict, command: Command) -> dict[str, object]:
        school = School()
        school.read(self.db)
        if imported.get('origin') == 'calendar':
            sections = {r['row']: r['section'] for r in imported['sheets'][0]['courses']}
            pinned = {(section_id(s), s['start'][:10]) for s in imported['existing_sessions']}
            for correction in command.corrections:
                for day in correction.dates:
                    if (sections.get(correction.row), day.isoformat()) in pinned:
                        raise WorkflowError(f'This section already has a published session on {day}.')
        if command.scheduling_calendar and not imported.get('origin'):
            school.rooms = tuple(dict.fromkeys(r.strip() for r in command.scheduling_calendar.rooms if r.strip()))
            school.closed.update(command.scheduling_calendar.closures)
        if command.resources:
            resources = command.resources
            school.windows = {}
            school.rooms = tuple(resources.rooms)
            school.closed.update(date.fromisoformat(day) for day in resources.holidays)
            for name, info in resources.teachers.items():
                key = teacher_key(name)
                school.windows['teacher', key] = info.available
                for year, target in info.annual_target.items():
                    school.targets[key, year] = {target + info.opening_carry.get(year, 0)}
            for room, details in resources.rooms.items():
                school.windows['room', room.strip().casefold()] = details.available
        # A sheet's target belongs only to its identified teacher, never a later automatic assignment.
        for sheet in imported['sheets']:
            names = {teacher_key(r.get('teacher', '')) for r in sheet['courses']}
            if len(names) != 1 or not names <= profiles().keys():
                continue
            owner = next(iter(names))
            for summary in sheet['summaries']:
                if summary.get('kind') == 'target' or summary['label'].strip().rstrip(':').casefold() == 'soll':
                    for year, value in zip(sheet.get('years', []), summary['values']):
                        if type(value) in (int, float) and value >= 0 and int(value) == value:
                            school.targets[owner, year].add(int(value))
        draft = WorkbookScheduler().build(imported, command.corrections, school)
        if imported.get('origin')=='calendar':
            verify_sessions(imported,draft['sessions'])
        unmapped = [name for sheet in imported['sheets'] for name in sheet.get('unmapped_sheets', [])]
        targets: dict[str, dict[int, Optional[int]]] = {}
        for row in draft['approved']:
            name = row['teacher']
            if name and row['dates']:
                years = targets.setdefault(name, {})
                for day in row['dates']:
                    years.setdefault(int(day[:4]), None)
        for sheet in imported['sheets']:
            assigned = {entry['teacher'] for entry in draft['approved']
                        if entry['sheet'] == sheet['sheet'] and entry['teacher']}
            if len(assigned) != 1:
                continue
            teacher = next(iter(assigned))
            if any(teacher_key(r.get('teacher', '')) != teacher_key(teacher) for r in sheet['courses']):
                continue
            if re.fullmatch(r'Planung\s*\d+',sheet['sheet'],re.I) and teacher_key(sheet['sheet']) != teacher_key(teacher):
                continue
            if teacher not in targets:
                continue
            for summary in sheet['summaries']:
                if summary.get('kind') != 'target' and summary['label'].strip().rstrip(':').casefold() != 'soll':
                    continue
                for year, value in zip(sheet.get('years', [2027, 2028]), summary['values']):
                    if year in targets[teacher] and type(value) in (int, float) and value >= 0 and int(value) == value:
                        targets[teacher][year] = int(value)
        identifier = str(uuid5(NAMESPACE_URL, json.dumps([imported['id'], imported.get('version',0), sorted(draft['approved'],key=lambda r:(r['sheet'],r['row']))], sort_keys=True, default=str)))
        if self.db.execute('SELECT 1 FROM plans WHERE id=?',(identifier,)).fetchone():
            return self.get(identifier)
        state = dict(id=identifier, status='draft', mode='workbook', sessions=draft['sessions'], solver=draft['solver'],
                     teachers=targets,
                     source=dict(id=imported['id'], sha256=imported['sha256'],
                                 approved=draft['approved'], pending=draft['pending'], unmapped_sheets=unmapped))
        if imported.get('origin')=='calendar':
            state['source'].update(baseline_id=imported['baseline_id'],source_year=imported['source_year'],calendar_source=imported['calendar']['source'])
        self.db.execute('INSERT INTO plans VALUES (?, ?)', (state['id'], json.dumps(state)))
        return state

    def from_review(self, imported: dict, command: Command) -> dict[str, object]:
        resources = command.resources
        assert resources is not None
        rows = {(sheet['sheet'], entry['row']): entry
                for sheet in imported['sheets'] for entry in sheet['courses']}
        approved = {}
        lessons = []
        for review in command.reviewed:
            key = (review.sheet, review.row)
            source = rows.get(key)
            if source is None or key in approved:
                raise WorkflowError('A selected workbook row is missing or listed more than once.')
            dates = {day.isoformat() for day in review.dates}
            if len(dates) != len(review.dates) or not review.holiday_exception_dates.issubset(review.dates):
                raise WorkflowError(f'{key} contains duplicate session dates or an exception for a date outside the review.')
            years = source.get('years', [2027, 2028])
            if any(day.year not in years for day in review.dates):
                raise WorkflowError(f'{key} contains a session in a year without a UE column.')
            totals = [sum(day.year == year for day in review.dates) * review.ue for year in years]
            if ((totals != source['ue'] or not dates.issubset(source['dates']) or review.corrected_time)
                    and not review.evidence.strip().casefold().startswith('correction:')):
                raise WorkflowError(f'{key} differs from the workbook. Start the evidence with “Correction:” and cite the confirmed source.')
            approved[key] = dict(**review.model_dump(mode='json'), original_ue=source['ue'], reviewed_ue=totals, years=years)
            if not dates:
                continue
            times = re.search(r'(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})', (review.corrected_time or source['period']))
            if times is None:
                raise WorkflowError(f'Missing a clear teaching time for {key}.')
            for day in sorted(review.dates):
                start, end = (datetime.combine(day, datetime.strptime(time, '%H:%M').time())
                              for time in times.groups())
                slots = [Slot(start=start, end=end, teacher=teacher, room=room)
                         for teacher in resources.teachers for room in resources.rooms]
                lessons.append(Lesson(id=f'{review.sheet}!{review.row}/{day}',
                                      course=f'{review.sheet}!{review.row}', qualification_title=source['title'], skill=review.skill,
                                      size=review.size, ue=review.ue, confirmed=True, slots=slots,
                                      holiday_exception=day in review.holiday_exception_dates))
        plan = Plan(**resources.model_dump(), lessons=lessons)
        sessions = Scheduler().solve(plan, calendars(self.db))
        remaining = [dict(sheet=name, row=row, title=entry['title'], status='pending')
                     for (name, row), entry in rows.items() if (name, row) not in approved]
        state = dict(id=str(uuid4()), status='draft', sessions=sessions,
                     teachers=resources.model_dump(mode='json')['teachers'],
                     source=dict(id=imported['id'], sha256=imported['sha256'],
                                 approved=list(approved.values()), pending=remaining,
                                 unmapped_sheets=[name for sheet in imported['sheets']
                                                  for name in sheet.get('unmapped_sheets', [])]))
        self.db.execute('INSERT INTO plans VALUES (?, ?)', (state['id'], json.dumps(state)))
        return state


def main() -> None:
    try:
        command = Command.model_validate_json(sys.stdin.buffer.read())
        with closing(sqlite3.connect(os.environ['PLANBAR_SCHEDULE_DB'])) as database:
            with database:
                if command.action != 'import':
                    database.execute('BEGIN IMMEDIATE')
                result = Workflow(database).execute(command, reviewer=os.environ.get('PLANBAR_VERIFIED_REVIEWER', ''))
    except VersionConflict as exc:
        result = dict(error=str(exc),code="version_conflict",latest_id=exc.record_id)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ' / '.join(str(key+1) if isinstance(key,int) else str(key).replace('_',' ') for key in error['loc'])
        result = {'error': f"Check {field}. {error['msg']}"}
    except (WorkbookError, WorkflowError, ValueError, TypeError) as exc:
        result = {'error': str(exc)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()

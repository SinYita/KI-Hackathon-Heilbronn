"""Shared change requests. All checks, decisions and timetable updates share one transaction."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote
from uuid import UUID

from pydantic import BaseModel, Field

from allocation import Block, School
from availability import local
from qualifications import checked_evidence, teacher_key, profiles, qualification_issue
from registrar import SessionChange, change_sessions, review_changes
from school_ledger import fingerprint

if TYPE_CHECKING:
    from schedule_workflow import Workflow, Command

Record = dict[str, Any]


class Selection(BaseModel):
    plan: str
    session: str
    expected_start: str
    expected_teacher: str
    teacher: str = ''


class Request(BaseModel):
    key: UUID
    kind: Literal['substitute','postpone','cancel']
    reason: str = Field(min_length=1,max_length=150)
    note: str = Field(default='',max_length=1000)
    weeks: int = Field(default=0,ge=0,le=52)
    sessions: list[Selection] = Field(min_length=1,max_length=500)


def log(ticket: Record, actor: Record, title: str, detail: str = '') -> None:
    ticket['version'] += 1
    ticket['history'].append(dict(ts=datetime.now(timezone.utc).isoformat(),actor=actor,
                                  title=title,detail=actor['name']+(' · '+detail if detail else '')))


def teaching_requirement(lesson: Record) -> str:
    return (lesson.get('qualification_title') or lesson['course']) + ' ' + lesson.get('skill', '')


class Cover:
    """One school snapshot per transaction. Keep other teachers' calendars private."""
    def __init__(self, workflow: Workflow, staff: list[str], records: list[Record] | None = None) -> None:
        self.school = School()
        self.school.read(workflow.db)
        self.staff = set(staff).intersection(profiles())
        self.pending: dict[tuple[str, str], str] = {}
        self.declined: set[tuple[str, str, str]] = set()
        if records is None:
            records = [json.loads(p) for (p,) in workflow.db.execute('SELECT payload FROM shared_tickets')]
        for ticket in records:
            for item in ticket['items']:
                key = (item['plan'], item['session'])
                teacher = item['proposedTeacherId']
                if ticket['status'].startswith('pending'):
                    self.pending[key] = ticket['status']
                    if teacher and item['substituteStatus'] == 'accepted':
                        self.reserve(teacher, item['expectedStart'], item['end'])
                elif item['substituteStatus'] == 'declined':
                    self.declined.add((*key, teacher))

    def reserve(self, teacher: str, start: str, end: str) -> None:
        a, b = local(start), local(end)
        self.school.busy['teacher', teacher, a.date()].append((a.hour*60+a.minute, b.hour*60+b.minute))

    def free(self, teacher: str, lesson: Record) -> bool:
        start, end = local(lesson['start']), local(lesson['end'])
        slot = Block(lesson['course'], (start.date(),), start.hour*60+start.minute,
                     end.hour*60+end.minute, lesson['ue'], [teacher], [])
        return start.date() == end.date() and self.school.free('teacher', teacher, slot)

    def verify(self, teacher: str, lesson: Record) -> None:
        if teacher not in self.staff or teacher == teacher_key(lesson['teacher']):
            raise ValueError('Choose a different qualified teacher with an active account.')
        checked_evidence(teacher, teaching_requirement(lesson))
        if not self.free(teacher, lesson):
            raise ValueError('This teacher is unavailable. Refresh and choose another substitute.')

    def options(self, plan: str, lesson: Record) -> list[Record]:
        key = (plan, lesson['id'])
        if key in self.pending:
            return []
        owner = teacher_key(lesson['teacher'])
        year = local(lesson['start']).year
        requirement = teaching_requirement(lesson)
        candidates = [t for t in self.staff if t != owner and (*key, t) not in self.declined
                      and not qualification_issue(t, requirement) and self.free(t, lesson)]

        def rank(t: str) -> tuple[float, str, str]:
            target = self.school.target((t, year))
            # Same single-block marginal squared-gap objective as annual allocation.
            score = (2*(self.school.load[t, year]-target)+lesson['ue']) / max(1, target)
            return score, profiles()[t]['name'], t

        return [dict(id=t, name=profiles()[t]['name']) for t in sorted(candidates, key=rank)]


def file_request(workflow: Workflow, command: Command, existing: list[Record]) -> Record:
    request = command.ticket
    if not command.actor or not request or not request.reason.strip():
        raise ValueError('Select sessions and a reason for the request.')
    actor = command.actor.model_dump()
    key = 'cr-'+str(request.key)
    digest = fingerprint([actor['id'],request.model_dump(mode='json')])
    busy = set()
    for prior in existing:
        if prior['id']==key:
            if digest!=prior['digest']:
                raise ValueError('This request has already been submitted with different details.')
            return prior
        if prior['status'].startswith('pending'):
            busy.update((i['plan'],i['session']) for i in prior['items'])
    if bool(request.weeks) != (request.kind=='postpone'):
        raise ValueError('Enter the number of weeks only for a postponement.')
    cover = Cover(workflow, command.staff_ids, existing) if request.kind == 'substitute' else None
    loaded: dict[str,Record] = {}
    owners: set[str] = set()
    items = []
    for change in request.sessions:
        if change.plan not in loaded:
            plan = workflow.get(change.plan)
            if plan.get('status')!='published':
                raise ValueError('Choose a published schedule.')
            loaded[change.plan] = {s['id']:s for s in plan['sessions'] if s['id'] not in plan.get('actuals',{})}
        lesson = loaded[change.plan].get(change.session)
        if not lesson or lesson['start']!=change.expected_start or teacher_key(lesson['teacher'])!=change.expected_teacher:
            raise ValueError('This session ended or changed. Reload the schedule.')
        owner = teacher_key(lesson['teacher'])
        owners.add(owner)
        if len(owners)>1 or (command.actor_role!='admin' and actor['id']!=owner):
            raise ValueError('You can only request changes to your own sessions.')
        if (change.plan,change.session) in busy:
            raise ValueError('This session already has a pending request.')
        busy.add((change.plan,change.session))
        substitute = change.teacher
        if cover:
            cover.verify(substitute, lesson)
            cover.reserve(substitute, lesson['start'], lesson['end'])
        elif substitute:
            raise ValueError('Only substitutions can specify a new teacher.')
        items.append(dict(plan=change.plan,session=change.session,
                          sessionId='published:'+change.plan+':'+quote(change.session,safe="~()*!.'-_"),
                          course=lesson['course'],room=lesson['room'],end=lesson['end'],
                          expectedStart=lesson['start'],expectedTeacher=owner,proposedTeacherId=substitute or None,
                          substituteStatus='pending' if substitute else 'accepted',adminStatus='pending'))
    if request.kind == 'postpone':
        proposed = [SessionChange(**item.model_dump(), weeks=request.weeks) for item in request.sessions]
        try:
            review_changes(workflow.db, proposed, actor, datetime.now(timezone.utc))
        except ValueError as exc:
            # Booking errors may identify another teacher's class. Keep that information private.
            if command.actor_role == 'teacher' and 'conflict for ' in str(exc):
                raise ValueError('The teacher or room is already booked. Choose a different week.') from exc
            raise
    days = sorted(i['expectedStart'][:10] for i in items)
    record = dict(id=key,version=0,digest=digest,teacherId=owners.pop(),createdBy=actor,
                  createdAt=datetime.now(timezone.utc).isoformat(),items=items,history=[],
                  reason=request.reason,note=request.note,postponeWeeks=request.weeks,changeType=request.kind,
                  status='pending_substitute' if request.kind=='substitute' else 'pending_admin',
                  **{'from':days[0],'to':days[-1]})
    log(record,actor,'Request filed',request.kind+' · '+str(len(items))+' session(s)')
    return record


def act(workflow: Workflow, command: Command, ticket: Record, records: list[Record]) -> None:
    if not command.actor:
        raise ValueError('Sign in before responding.')
    actor = command.actor.model_dump()
    items = ticket['items']
    if command.action=='ticket_reply':
        idx = command.item_index
        if idx is None or idx>=len(items) or command.actor_role!='teacher' or items[idx]['proposedTeacherId']!=actor['id']:
            raise ValueError('Only the requested substitute may respond.')
        item = items[idx]
        if command.decision not in ('accepted','declined'):
            raise ValueError('Accept or decline the substitution.')
        if item['substituteStatus']==command.decision:
            return
        if item['substituteStatus']!='pending' or ticket['status']!='pending_substitute':
            raise ValueError('This request has already been answered.')
        if command.decision == 'accepted':
            plan = workflow.get(item['plan'])
            lesson = next((s for s in plan['sessions'] if s['id'] == item['session']), None)
            if (plan['status'] != 'published' or not lesson or lesson['id'] in plan.get('actuals', {})
                    or teacher_key(lesson['teacher']) != item['expectedTeacher']
                    or lesson['start'] != item['expectedStart'] or lesson['end'] != item['end']):
                raise ValueError('This session ended or changed. Reload the schedule.')
            Cover(workflow, command.staff_ids, records).verify(actor['id'], lesson)
        item['substituteStatus']=command.decision
        if command.decision=='declined':
            ticket['status']='declined'
            for other in items:
                other['adminStatus']='rejected'
        elif all(i['substituteStatus']=='accepted' for i in items):
            ticket['status']='pending_admin'
        log(ticket,actor,'Substitution '+command.decision,item['course']+' · '+item['expectedStart'][:10])
        return
    if command.actor_role!='admin' or command.action!='ticket_decide' or command.decision not in ('approved','declined'):
        raise ValueError('An administrator must decide this request.')
    if ticket['status']==command.decision and ticket.get('decidedBy')==actor:
        return
    if command.base_version!=ticket['version'] or not ticket['status'].startswith('pending'):
        raise ValueError('This request changed. Refresh the ticket list.')
    if command.decision=='approved':
        if ticket['status']!='pending_admin' or any(i['substituteStatus']!='accepted' for i in items):
            raise ValueError('Wait for every substitute to accept.')
        if any(i['proposedTeacherId'] and i['proposedTeacherId'] not in command.staff_ids for i in items):
            raise ValueError('The substitute account is inactive. Reject this request and choose another teacher.')
        changes = [SessionChange(plan=i['plan'],session=i['session'],expected_start=i['expectedStart'],
                                 expected_teacher=i['expectedTeacher'],teacher=i['proposedTeacherId'] or '',
                                 weeks=ticket['postponeWeeks']) for i in items]
        if ticket['changeType']=='cancel':
            cancellations: dict[str,list[str]] = {}
            for c in changes:
                cancellations.setdefault(c.plan,[]).append(c.session)
            for identifier in cancellations:
                workflow.get(identifier)
            workflow._execute(command.model_copy(update=dict(action='cancel_published_sessions',
                              cancellations=cancellations,changes=changes)), '')
        else:
            change_sessions(workflow.db,changes,actor,datetime.now(timezone.utc))
    for item in items:
        item['adminStatus']='approved' if command.decision=='approved' else 'rejected'
    ticket.update(status=command.decision,decidedBy=actor)
    log(ticket,actor,'Request '+command.decision)


def tickets(workflow: Workflow, command: Command) -> Record:
    if not command.actor or command.actor_role not in ('teacher','admin'):
        raise ValueError('Sign in to open tickets.')
    user = command.actor.id
    records = [json.loads(p) for (p,) in workflow.db.execute('SELECT payload FROM shared_tickets ORDER BY rowid')]
    if command.action=='ticket_list':
        visible = []
        for record in records:
            if command.actor_role!='admin' and record['teacherId']!=user:
                if not any(i['proposedTeacherId']==user for i in record['items']):
                    continue
                record['note']=''
                record['reason']='Substitute requested'
                record['items']=[dict(item,replyIndex=idx) for idx,item in enumerate(record['items'])
                                 if item['proposedTeacherId']==user]
                record['history']=[h for h in record['history'] if h['actor']['id']==user]
            visible.append(record)
        return dict(requests=visible,viewer=user,staff=command.staff_ids)
    if command.action=='ticket_create':
        ticket = file_request(workflow,command,records)
    else:
        ticket = next((r for r in records if r['id']==command.id),None)
        if ticket is None:
            raise ValueError('Request not found.')
        act(workflow,command,ticket,records)
    workflow.db.execute('INSERT INTO shared_tickets VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                        (ticket['id'],json.dumps(ticket)))
    return dict(id=ticket['id'],status=ticket['status'],version=ticket['version'])

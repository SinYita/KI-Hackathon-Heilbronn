"""Build and compare a target-year review against an immutable published baseline."""
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field

from qualifications import qualification_issue, teacher_key
from schedule_preview import Pattern
from school_calendar import is_public_holiday
from workbook_schedule import Session, WorkbookScheduler


class SectionRule(BaseModel):
    section: str
    active: bool = True
    title: str
    teacher: str
    room: str
    time: str
    ue: int = Field(gt=0,le=24)
    start: date
    end: date
    weekdays: list[int]
    interval_weeks: int = Field(default=1,ge=1,le=52)
    exclude: list[date] = Field(default_factory=list)
    include: list[date] = Field(default_factory=list)


class Unavailable(BaseModel):
    kind: str
    name: str
    day: date


class Calendar(BaseModel):
    start: date
    end: date
    availability_source: str = Field(default="",max_length=500)
    source: str = Field(min_length=1,max_length=500)
    existing_matches: dict[str,str] = Field(default_factory=dict)
    closed: set[date] = Field(default_factory=set)
    unavailable: list[Unavailable] = Field(default_factory=list,max_length=500)
    rules: list[SectionRule] = Field(min_length=1,max_length=300)


def section_id(session: dict) -> str:
    if session.get('section_id'):
        return session['section_id']
    key, sep, tail = session['id'].rpartition('/')
    return key if sep and tail==session['start'][:10] else session['id']


def baseline_sections(plan: dict, year: int) -> list[dict]:
    if plan['status'] not in ('published','settled'):
        raise ValueError('Choose a published baseline plan.')
    groups = defaultdict(list)
    for session in plan['sessions']:
        if int(session['start'][:4])==year:
            groups[section_id(session)].append(session)
    result = []
    for key, sessions in sorted(groups.items()):
        sessions.sort(key=lambda s:s['start'])
        first=sessions[0]
        result.append(dict(section=key,title=first['course'],teacher=first['teacher'],room=first['room'],
                           time=first['start'][11:16]+'-'+first['end'][11:16],ue=first['ue'],
                           dates=[s['start'][:10] for s in sessions],
                           weekdays=sorted({date.fromisoformat(s['start'][:10]).isoweekday() for s in sessions})))
    if not result:
        raise ValueError('No baseline sessions in the selected year.')
    return result


def restrictions(calendar: dict, day: str, teacher: str, room: str) -> list[str]:
    issues=[]
    for event in calendar.get('unavailable',[]):
        if event['day']!=day:
            continue
        if event['kind']=='teacher' and teacher_key(event['name'])==teacher_key(teacher):
            issues.append(f'Teacher unavailable: {teacher} on {day}.')
        if event['kind']=='room' and event['name'].strip().casefold()==room.strip().casefold():
            issues.append(f'Room closed: {room} on {day}.')
    return issues


def proposal(plan: dict, year: int, calendar: Calendar) -> dict:
    original={s['section']:s for s in baseline_sections(plan,year)}
    keys=[r.section.strip() for r in calendar.rules]
    if len(keys)!=len(set(keys)) or not all(keys) or not set(original)<=set(keys):
        raise ValueError('Keep each baseline section once; give new sections distinct IDs.')
    if calendar.start.year!=year+1 or calendar.end.year!=year+1 or calendar.end<calendar.start or not calendar.source.strip():
        raise ValueError('Confirm the target-year term boundaries and calendar source.')
    if any(r.kind not in ('room','teacher') or not r.name.strip() or r.day.year!=year+1 for r in calendar.unavailable):
        raise ValueError('Enter a teacher absence or room closure in the target year.')
    pinned=[s for s in plan['sessions'] if int(s['start'][:4])==year+1]
    if not set(calendar.existing_matches)<={s['id'] for s in pinned}:
        raise ValueError('Existing session reference is outside the selected baseline.')
    resolved=[]
    for s in pinned:
        section=section_id(s)
        match=calendar.existing_matches.get(s['id'])
        if section not in keys and any(r.title.casefold()==s['course'].casefold() for r in calendar.rules):
            if match not in keys and match!='(separate)':
                raise ValueError(f"Confirm the section identity for existing session {s['id']}.")
            section=match if match!='(separate)' else section
        resolved.append(dict(s,section_id=section))
    pinned=resolved
    existing={(section_id(s),s['start'][:10]) for s in pinned}
    rows=[]
    cal=calendar.model_dump(mode='json')
    cal['closed']=sorted(cal['closed'])
    for rule in calendar.rules:
        if not rule.active:
            continue
        if rule.start<calendar.start or rule.end>calendar.end or any(not calendar.start<=d<=calendar.end for d in rule.include):
            raise ValueError('Section dates and exceptions must fall within the confirmed term.')
        expanded=Pattern(**rule.model_dump()).expand()
        old=original.get(rule.section)
        for day in expanded.dates:
            if is_public_holiday(day) or (rule.section,day.isoformat()) in existing or (day in calendar.closed and day not in rule.include):
                continue
            issues=restrictions(cal,day.isoformat(),rule.teacher,rule.room)
            if not calendar.availability_source.strip(): issues.append('Resource availability needs confirmation.')
            warning=qualification_issue(rule.teacher,rule.title)
            if warning: issues.append(warning)
            if not rule.room.strip(): issues.append('Room assignment needed.')
            row=dict(section=rule.section,title=rule.title,teacher=rule.teacher,room=rule.room,
                     period=rule.time,dates=[day.isoformat()],years=[year+1],ue=[rule.ue],
                     suggestions=dict(units=rule.ue),issues=[],renewal_issues=issues,
                     disposition='Needs review' if issues else 'New' if not old else 'Changed' if
                     any(old[k]!=getattr(rule,k) for k in ('teacher','room','time','ue','title')) else 'Continuing')
            rows.append(row)
    rows.sort(key=lambda r:(r['section'],r['dates'][0]))
    if len(rows)>2000: raise ValueError('Limit the renewal to 2,000 sessions.')
    for i,r in enumerate(rows,1): r['row']=i
    digest=sha256(json.dumps(cal,sort_keys=True).encode()).hexdigest()
    return dict(id=str(uuid5(NAMESPACE_URL,f"renewal/{plan['id']}/{year}")),status='review',origin='calendar',
                baseline_id=plan['id'],source_year=year,calendar=cal,sha256=digest,version=0,
                description=f"Renewal for {year+1}: {calendar.source}",existing_sessions=pinned,
                sheets=[dict(sheet='Annual renewal',courses=rows,years=[year+1],summaries=[],issues=[])])


def verify_sessions(source: dict, sessions: list[dict]) -> None:
    if source.get('origin')!='calendar': return
    sections={r['row']:r for r in source['sheets'][0]['courses']}
    pinned=source['existing_sessions']
    calendar=source['calendar']
    included={r['section']:set(r['include']) for r in calendar['rules']}
    for s in sessions:
        row=sections[int(s['id'].rsplit('!',1)[1].split('/')[0])]
        key=s['section_id']=row['section']
        day=s['start'][:10]
        if not calendar['start']<=day<=calendar['end'] or (day in calendar['closed'] and day not in included[key]):
            raise ValueError('Session falls outside the applicable teaching calendar: '+day)
        if any(section_id(p)==key and p['start'][:10]==day for p in pinned):
            raise ValueError('This section already has a published session on '+day)
        issues=restrictions(calendar,day,s['teacher'],s['room'])
        if issues: raise ValueError(' '.join(issues))
    intervals=[Session(s['id'],s['course'],s['teacher'],s['room'],datetime.fromisoformat(s['start']),
                       datetime.fromisoformat(s['end']),s['ue'],s['course']) for s in sessions+pinned]
    WorkbookScheduler.check_conflicts(intervals)
    if len({(s['section_id'],s['start'][:10]) for s in sessions})!=len(sessions):
        raise ValueError('Two proposed sessions have the same section and day.')

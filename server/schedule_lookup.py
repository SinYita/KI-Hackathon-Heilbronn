"""Answer timetable questions from a read-only snapshot, never the seed timetable."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3

from attendance import TEACHING_ZONE, synchronize_attendance
from allocation import School
from qualifications import (active_profiles, directory_with_evidence, profiles, qualification_issue,
                            requirement, teacher_key)
from registrar import effective


def lookup(database: Path, request: dict) -> dict:
    if not database.is_file():
        raise ValueError("The published calendar is unavailable. Please open Dashboard and try again.")
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'plans' not in tables:
            raise ValueError("The published calendar is unavailable. Please open Dashboard and try again.")
        token = active_profiles.set(directory_with_evidence(db) if 'qualification_records' in tables else None)
        try:
            return dict(intent='lookup', topic=request['topic'], text=answer(db, request))
        finally:
            active_profiles.reset(token)


def answer(db: sqlite3.Connection, request: dict) -> str:
    fields, topic = request['filters'], request['topic']
    message = request['message'].casefold()
    names = {key: p['name'] for key, p in profiles().items()}
    wanted = fields.get('teacher', '').strip().casefold()
    query = wanted or message
    matched = [key for key, name in names.items()
               if teacher_key(query) == key or any(re.search(r'(?<![a-z])'+re.escape(word)+r'(?![a-z])', query)
                                                   for word in name.casefold().split() if len(word) > 1)]
    if wanted and teacher_key(wanted) in names:
        matched = [teacher_key(wanted)]
    if (wanted and not matched) or len(matched) > 1:
        return 'Please specify one teacher by full name.'
    selected = matched or list(names)
    language, level = fields.get('language'), fields.get('level')
    if topic == 'qualifications':
        rows = []
        for key in selected:
            profile = profiles()[key]
            if language and level:
                issue = qualification_issue(key, language+' '+level)
                if not issue:
                    rows.append(names[key]+' · '+language+' '+level+' · '+profile['languages'][language]['source'])
                elif matched:
                    rows.append(issue)
            else:
                for lang, evidence in profile['languages'].items():
                    if language and language != lang:
                        continue
                    limit = profile.get('limits', {}).get(lang, evidence['level'])
                    if limit:
                        rows.append(f"{names[key]} · {lang} through {min(limit,evidence['level'])} · {evidence['source']}")
        return 'Teaching evidence and limits · Availability not checked\n' + ('\n'.join(rows) or 'No matching evidence.')

    now = datetime.now(TEACHING_ZONE)
    first, last = fields.get('start'), fields.get('end') or fields.get('start')
    if topic == 'workload' and not first:
        first, last = f'{now.year}-01-01', f'{now.year}-12-31'
    if first and last and first > last:
        return 'Check the start and end dates.'
    window = fields.get('window')
    if window and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d', window):
        return 'Please specify a time range, for example 09:00-11:00.'
    rows, totals = [], defaultdict(lambda: [0,0])
    records = db.execute("SELECT payload FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled')")
    for (payload,) in records:
        plan = synchronize_attendance(json.loads(payload), now)
        for session in plan['sessions']:
            actual = plan.get('actuals', {}).get(session['id'], {})
            if actual.get('status') == 'cancelled':
                continue
            start, end, teacher = effective(session, actual)
            key, day = teacher_key(teacher), start.date().isoformat()
            if key not in selected or (first and day < first) or (last and day > last):
                continue
            if not first and start.date() < now.date():
                continue
            if window and (end.strftime('%H:%M') <= window[:5] or start.strftime('%H:%M') >= window[6:]):
                continue
            lang, rank = requirement(session.get('qualification_title') or session['course'])
            if (language and language != lang) or (level and level != rank):
                continue
            room = session['room']
            if fields.get('room') and room.casefold().replace(' ','') != fields['room'].casefold().replace(' ',''):
                continue
            status = actual.get('status','scheduled')
            units = actual.get('ue', session['ue'])
            totals[key][int(status != 'completed')] += units
            rows.append(f"{day} {start:%H:%M}–{end:%H:%M} · {session['course']} · {names[key]} · {room} · {status}")
    if topic == 'workload':
        school = School()
        school.read(db)
        year = int(first[:4])
        whole_year = first == f'{year}-01-01' and last == f'{year}-12-31'
        lines = []
        for key in selected:
            suffix = f' · annual target {school.target((key, year))} UE' if whole_year else ''
            lines.append(f'{names[key]} · {totals[key][0]} completed UE · {totals[key][1]} scheduled UE'+suffix)
        return f'Published workload · {first} – {last}\n' + '\n'.join(lines)
    scope = first + (' – '+last if last != first else '') if first else 'From today'
    summary = f'Published timetable · {scope} · Berlin time · {len(rows)} sessions'
    if len(rows) > 20:
        summary += ' (first 20 shown)'
    return '\n'.join([summary, *sorted(rows)[:20]])

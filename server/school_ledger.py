"""One school ledger per calendar year. Run inside the scheduling write transaction."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from qualifications import teacher_key, profiles

if TYPE_CHECKING:
    from schedule_workflow import Command, Workflow

Record = dict[str, Any]


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def published(db: sqlite3.Connection) -> list[Record]:
    return [json.loads(p) for (p,) in db.execute(
        "SELECT payload FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled') ORDER BY id")]


def entries(plans: list[Record], year: int) -> list[Record]:
    result = []
    seen: set[tuple[str, str]] = set()
    for plan in plans:
        for lesson in plan['sessions']:
            actual = plan.get('actuals', {}).get(lesson['id'], {})
            scheduled = int(lesson['start'][:4]) == year
            taught = actual.get('status') == 'completed' and int(actual['date'][:4]) == year
            if not scheduled and not taught:
                continue
            identity = (plan['id'], lesson['id'])
            if identity in seen:
                raise ValueError('Duplicate session in a published schedule. Correct the source before closing.')
            seen.add(identity)
            result.append(dict(plan=plan['id'], session=lesson['id'], course=lesson['course'],
                               start=lesson['start'], end=lesson['end'], room=lesson['room'],
                               teacher=teacher_key(lesson['teacher']), planned=lesson['ue'] if scheduled else 0,
                               status=actual.get('status','scheduled'), actual=actual['ue'] if taught else 0,
                               actual_teacher=teacher_key(actual['teacher']) if actual else '',
                               actual_date=actual.get('date','')))
    return sorted(result, key=lambda x:(x['start'],x['plan'],x['session']))


def guard_closed_years(db: sqlite3.Connection) -> None:
    closed = db.execute("SELECT year,payload FROM school_years WHERE json_extract(payload,'$.status')='closed'").fetchall()
    if not closed:
        return
    plans = published(db)
    for year, payload in closed:
        if fingerprint(entries(plans,year)) != json.loads(payload)['ledger_hash']:
            raise ValueError(f'{year} is closed. Reopen the school year before changing these sessions.')


def saved(db: sqlite3.Connection, year: int) -> Record:
    row = db.execute('SELECT payload FROM school_years WHERE year=?',(year,)).fetchone()
    return json.loads(row[0]) if row else {}


def school_year(workflow: Workflow, command: Command) -> Record:
    db = workflow.db
    year = command.source_year
    if not year or not command.actor or command.actor_role != 'admin':
        raise ValueError('Select a year and sign in as an administrator.')
    action = command.action
    old = saved(db, year)
    version = old.get('version',0)
    if action != 'school_review' and version != command.settlement_version:
        raise ValueError('Another administrator changed this year. Reload the annual review.')
    history = old.get('history',[])
    event = dict(actor=command.actor.model_dump(), at=datetime.now(timezone.utc).isoformat(),
                 version=version+1, action=action)
    if old.get('status') == 'closed':
        if action == 'school_review':
            return old
        if action != 'school_reopen' or not command.reason.strip():
            raise ValueError('Enter the reason for reopening this closed year.')
        if saved(db, year+1).get('status') == 'closed':
            raise ValueError(f'Reopen {year+1} first. Its opening balances are locked.')
        event['reason'] = command.reason.strip()
        event['previous'] = {key:old[key] for key in ('target','planned','actual','carry')}
        db.execute('INSERT INTO school_archive VALUES (?,?,?)',(year,version,json.dumps(old)))
        old.update(status='open', version=version+1, history=history+[event])
        db.execute('UPDATE school_years SET payload=? WHERE year=?',(json.dumps(old),year))
        return school_year(workflow, command.model_copy(update={'action':'school_review'}))

    if action == 'school_reopen':
        raise ValueError('This year is already open.')
    plans = [workflow.get(identifier) for (identifier,) in db.execute(
        "SELECT id FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled') ORDER BY id").fetchall()]
    lines = entries(plans,year)
    prior = saved(db,year-1)
    opening = {r['teacher']:r['carry'] for r in prior['rows']} if prior.get('status')=='closed' else {}
    totals: dict[str,Record] = {}

    def row(key: str) -> Record:
        return totals.setdefault(key,dict(teacher=key,name=profiles().get(key,{}).get('name',key),
                                          planned=0,actual=0,scheduled=0,completed=0,cancelled=0,
                                          opening=opening.get(key),target_hints=[]))

    for item in lines:
        if item['planned']:
            r = row(item['teacher'])
            r['planned'] += item['planned']
            if item['status'] in ('scheduled','cancelled'):
                r[item['status']] += 1
        if item['actual']:
            r = row(item['actual_teacher'])
            r['actual'] += item['actual']
            r['completed'] += 1
    for teacher, carry in opening.items():
        if carry:
            row(teacher)
    for plan in plans:
        for name, resource in plan.get('teachers',{}).items():
            targets = resource if plan.get('mode')=='workbook' else resource.get('annual_target',{})
            target = targets.get(str(year))
            if target is not None:
                hints = row(teacher_key(name))['target_hints']
                if target not in hints:
                    hints.append(target)
    pending = sum(r['scheduled'] for r in totals.values())
    plan_ids = {line['plan'] for line in lines}
    ticket_count = sum(any(i['expectedStart'].startswith(str(year)) for i in json.loads(payload)['items'])
                       for (payload,) in db.execute("SELECT payload FROM shared_tickets WHERE json_extract(payload,'$.status') IN ('pending_admin','pending_substitute')"))
    rows = [totals[k] for k in sorted(totals)]
    digest = fingerprint([lines,rows,ticket_count,version])
    result = dict(year=year, version=version, status='open', history=history, rows=rows,
                  plan_count=len(plan_ids), pending=pending, tickets=ticket_count, sessions=lines,
                  planned=sum(r['planned'] for r in rows), actual=sum(r['actual'] for r in rows),
                  digest=digest,ledger_hash=fingerprint(lines))
    if action=='school_review':
        if old.get('rows'):
            result['previous'] = old['rows']
        return result
    if action!='school_close' or not rows or pending or ticket_count:
        raise ValueError('Resolve outstanding sessions and requests before closing a non-empty year.')
    if command.digest != digest:
        raise ValueError('The timetable or opening balances changed. Reload before confirming.')
    if saved(db,year+1).get('status')=='closed':
        raise ValueError(f'Reopen {year+1} first. Its opening balances are locked.')
    if set(command.annual_decisions)!=set(totals):
        raise ValueError('Confirm each teacher exactly once for this year.')
    for key, years in command.annual_decisions.items():
        decision = years.get(year)
        if (len(years)!=1 or not decision or decision.target is None or decision.carry is None
                or not decision.target_source.strip() or not decision.carry_rule.strip()):
            raise ValueError('Provide an effective target, signed carryover and both sources for each teacher.')
        r = row(key)
        r.update(decision.model_dump(),variance=r['actual']-decision.target)
    result.update(status='closed',version=version+1,history=history+[event],
                  target=sum(r['target'] for r in rows),carry=sum(r['carry'] for r in rows))
    db.execute('INSERT OR REPLACE INTO school_years VALUES (?,?)',(year,json.dumps(result)))
    return result

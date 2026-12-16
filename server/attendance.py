"""Derive attendance from the published local end time without changing planned UE."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from qualifications import teacher_key

TEACHING_ZONE = ZoneInfo('Europe/Berlin')


def end_in_utc(value: str) -> datetime:
    end = datetime.fromisoformat(value)
    if end.tzinfo is None:
        end = end.replace(tzinfo=TEACHING_ZONE)
    return end.astimezone(timezone.utc)


def synchronize_attendance(plan: dict[str, Any], now: datetime) -> dict[str, Any]:
    if plan.get('status') not in ('published', 'settled'):
        return plan
    actuals = dict(plan.get('actuals', {}))
    changed = False
    proofs = {f"{row['sheet']}!{row['row']}": row.get('qualification_evidence')
              for row in plan.get('source', {}).get('approved', [])}
    for session in plan['sessions']:
        if session['id'] not in actuals and end_in_utc(session['end']) <= now.astimezone(timezone.utc):
            actuals[session['id']] = dict(status='completed', date=session['start'][:10],
                teacher=session['teacher'], ue=session['ue'], automatic=True,
                qualification=session.get('qualification') or proofs.get(session['id'].rsplit('/', 1)[0]))
            changed = True
    summary: dict[tuple[str, int], dict[str, Any]] = {}

    def row(teacher: str, year: int) -> dict[str, Any]:
        key = (teacher_key(teacher), year)
        return summary.setdefault(key, dict(teacher=key[0], year=year, planned=0, actual=0,
                                           scheduled=0, completed=0, cancelled=0))

    for session in plan['sessions']:
        target = row(session['teacher'], int(session['start'][:4]))
        target['planned'] += session['ue']
        actual = actuals.get(session['id'])
        if not actual:
            target['scheduled'] += 1
        elif actual['status'] == 'cancelled':
            target['cancelled'] += 1
        elif actual['status'] == 'completed':
            completed = row(actual['teacher'], int(actual['date'][:4]))
            completed['actual'] += actual['ue']
            completed['completed'] += 1
    return dict(plan, actuals=actuals, attendance=[summary[key] for key in sorted(summary)],
                attendance_version=plan.get('attendance_version', 0) + int(changed))

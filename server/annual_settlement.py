"""Reconcile a published plan with actual teaching and separately confirmed annual values."""
import re
from datetime import date
from typing import Any, Optional

from pydantic import BaseModel, Field

from qualifications import checked_evidence, teacher_key


class AnnualDecision(BaseModel):
    target: Optional[int] = Field(default=None, ge=0, strict=True)
    target_source: str = Field(default='', max_length=500)
    carry: Optional[int] = Field(default=None, strict=True)
    carry_rule: str = Field(default='', max_length=500)


def workbook_comparison(source: dict) -> list[dict]:
    comparisons = []
    for sheet in source.get('sheets', []):
        if not sheet.get('summaries'):
            continue
        for index, year in enumerate(sheet.get('years', [])):
            summaries = [dict(kind=s.get('kind'), label=s['label'], row=s['row'],
                              value=s['values'][index], formula=s['formulas'][index])
                         for s in sheet['summaries']]
            rows = [dict(row=r['row'], title=r['title'], value=r['ue'][index]) for r in sheet['courses']]
            total = sum(r['value'] for r in rows if r['value'] is not None)
            cached = [s['value'] for s in summaries if s['kind'] == 'ist']
            ist = cached[0] if len(cached) == 1 and type(cached[0]) in (int,float) else None
            formula = next((s['formula'] for s in summaries if s['kind']=='ist'),None)
            span = re.fullmatch(r'=SUM\(\$?([A-Z]+)\$?(\d+):\$?\1\$?(\d+)\)',str(formula),re.I)
            outside = [r['row'] for r in rows if r['value'] and
                       not int(span[2]) <= r['row'] <= int(span[3])] if span else []
            comparisons.append(dict(outside_sum=outside,sheet=sheet['sheet'], year=year, summaries=summaries, rows=rows,
                                    course_total=total, ist=ist, difference=None if ist is None else total-ist))
    return comparisons


def reconcile(plan: dict, actuals: dict[str, Any], decisions: dict[str, dict[int, AnnualDecision]],
              comparison: list[dict]) -> list[dict]:
    sessions = plan['sessions']
    if set(actuals) != {s['id'] for s in sessions}:
        raise ValueError('Record every published session as completed or cancelled.')
    totals: dict[tuple[str,int],dict] = {}

    def entry(teacher: str, year: int) -> dict:
        key = (teacher_key(teacher),year)
        return totals.setdefault(key,dict(teacher=key[0],year=year,planned=0,actual=0,
                                         source_target=None,source_opening=None,source_carry=None))

    for teacher, resource in plan['teachers'].items():
        targets = resource if plan.get('mode') == 'workbook' else resource['annual_target']
        for year, value in targets.items():
            row = entry(teacher,int(year))
            row['source_target'] = value
            if plan.get('mode') != 'workbook':
                row['source_opening'] = resource.get('opening_carry',{}).get(str(year))

    for item in comparison:
        # Numbered teacher sheets retain their original owner after reassignment.
        if not re.fullmatch(r'Planung\s*\d+',item['sheet'],re.I):
            continue
        row = entry(item['sheet'],item['year'])
        for kind, field in [('target','source_target'),('carry','source_carry')]:
            values = [s['value'] for s in item['summaries'] if s['kind']==kind]
            if len(values)==1:
                row[field] = values[0]

    for session in sessions:
        entry(session['teacher'], int(session['start'][:4]))['planned'] += session['ue']
        record = actuals[session['id']]
        record.qualification = None
        if record.status == 'cancelled' and record.ue == 0:
            continue
        if record.status != 'completed' or record.ue <= 0:
            raise ValueError('Completed sessions require positive UE; cancelled sessions require zero UE.')
        year = date.fromisoformat(record.date).year
        title = session.get('qualification_title') or session['course']
        if plan.get('mode') != 'workbook':
            title += ' '+session['skill']
        record.qualification = checked_evidence(record.teacher,title)
        entry(record.teacher,year)['actual'] += record.ue

    for teacher, years in decisions.items():
        for year in years:
            if (teacher,year) not in totals:
                raise ValueError('The annual decision refers to a teacher or year outside this reconciliation.')
    for (teacher,year), row in totals.items():
        decision = decisions.get(teacher,{}).get(year,AnnualDecision())
        if (decision.target is not None) != bool(decision.target_source.strip()):
            raise ValueError('Record both the effective annual target and its confirmation source.')
        if (decision.carry is not None) != bool(decision.carry_rule.strip()):
            raise ValueError('Record both the signed carryover amount and the applicable rule and source.')
        row.update(decision.model_dump())
        row['remaining_to_plan'] = None if decision.target is None else decision.target-row['planned']
        row['status'] = 'confirmed' if decision.target is not None and decision.carry is not None else 'pending'
    return [totals[key] for key in sorted(totals)]

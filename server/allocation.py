"""CP-SAT allocation shared by conversational proposals and reviewed Excel rows."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
import json
import sqlite3
from typing import Sequence

from ortools.sat.python import cp_model

from availability import Availability, calendars
from school_calendar import is_public_holiday
from qualifications import ROOT, profiles, teacher_key

ONLINE = {'online', 'remote', 'virtual'}
DEFAULT_ROOMS = ('R 1.01', 'R 1.12', 'R 2.04', 'R 2.14', 'R 3.08', 'Medienraum', 'Aula', 'PC-Raum')
Key = tuple[str, int]


@lru_cache(maxsize=1)
def quotas() -> dict[str, int]:
    return {t['id']: t['quota'] for t in json.loads((ROOT / 'knowledge/graph.json').read_text())['teachers']
            if t.get('quota')}


@dataclass
class School:
    load: Counter[Key] = field(default_factory=Counter)
    targets: dict[Key, set[int]] = field(default_factory=lambda: defaultdict(set))
    busy: dict[tuple[str, str, date], list[tuple[int, int]]] = field(default_factory=lambda: defaultdict(list))
    availability: dict[str, Availability] = field(default_factory=dict)
    closed: set[date] = field(default_factory=set)
    closed_years: set[int] = field(default_factory=set)
    rooms: Sequence[str] = DEFAULT_ROOMS
    windows: dict[tuple[str, str], list[tuple[datetime, datetime]]] | None = None

    def read(self, db: sqlite3.Connection) -> None:
        self.availability = calendars(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='school_years'").fetchone():
            self.closed_years = {year for (year,) in db.execute(
                "SELECT year FROM school_years WHERE json_extract(payload,'$.status')='closed'")}
        for (payload,) in db.execute("SELECT payload FROM plans WHERE json_extract(payload,'$.status') IN ('published','settled')"):
            plan = json.loads(payload)
            for name, info in plan.get('teachers', {}).items():
                targets = info if plan.get('mode') == 'workbook' else info.get('annual_target', {})
                for year, value in targets.items():
                    if value is not None:
                        self.targets[teacher_key(name), int(year)].add(int(value))
            for session in plan['sessions']:
                actual = plan.get('actuals', {}).get(session['id'], {})
                if actual.get('status') == 'cancelled':
                    continue
                start, end = (datetime.fromisoformat(session[k]) for k in ('start', 'end'))
                day = date.fromisoformat(actual['date']) if actual.get('date') else start.date()
                teacher = teacher_key(actual.get('teacher') or session.get('teacher', ''))
                room = session.get('room', '').casefold().strip()
                interval = (start.hour*60 + start.minute, end.hour*60 + end.minute)
                if teacher:
                    self.busy['teacher', teacher, day].append(interval)
                    self.load[teacher, day.year] += actual.get('ue', session.get('ue', 0))
                if room and room not in ONLINE:
                    self.busy['room', room, day].append(interval)

    def target(self, key: Key) -> int:
        teacher, _ = key
        values = self.targets.get(key, set())
        if len(values) == 1:
            return next(iter(values))
        return profiles()[teacher].get('details', {}).get('quota', quotas().get(teacher, 1))

    def free(self, kind: str, key: str, block: Block) -> bool:
        rule = self.availability.get(key) if kind == 'teacher' else None
        for day in block.dates:
            if rule and not rule.permits(day, block.start, block.end):
                return False
            if day in self.closed or any(a < block.end and block.start < b
                                         for a, b in self.busy.get((kind, key, day), ())):
                return False
            if self.windows is not None:
                start, end = (datetime(day.year, day.month, day.day, t//60, t%60) for t in (block.start, block.end))
                if not any(a <= start < end <= b for a, b in self.windows.get((kind, key), [])):
                    return False
        return True


@dataclass(frozen=True)
class Block:
    label: str
    dates: tuple[date, ...]
    start: int
    end: int
    ue: int
    teachers: Sequence[str]
    rooms: Sequence[str]


@dataclass(frozen=True)
class Pick:
    block: Block
    teacher: str
    room: str


def allocate(groups: list[list[Block]], school: School, *, alternatives: int = 1) -> tuple[list[Pick], str]:
    """One block per row, one teacher and room for every meeting in a block.

    With one conversational row, return successive best choices. For workbooks
    couple all rows in one model, including the already assigned rows.
    """
    if not groups:
        return [], 'EMPTY'
    if len(groups) > 2500 or sum(len(b.dates) * (len(b.teachers) + len(b.rooms))
                                 for g in groups for b in g) > 250000:
        raise ValueError('Too many resource choices. Narrow the date range or specify a teacher or room.')
    model = cp_model.CpModel()
    intervals: dict[tuple[str, str, date], list[cp_model.IntervalVar]] = defaultdict(list)
    annual: dict[Key, list[tuple[int, cp_model.IntVar]]] = defaultdict(list)
    selected: list[tuple[Block, cp_model.IntVar, dict[str, cp_model.IntVar], dict[str, cp_model.IntVar]]] = []
    for group in groups:
        choices = []
        for block in group:
            closed = next((day for day in block.dates if day in school.closed or is_public_holiday(day)), None)
            if closed:
                if len(group) == 1:
                    raise ValueError(f'{block.label}: {closed} is closed. Review the session dates.')
                continue
            present = model.new_bool_var('block')
            choices.append(present)
            allocations: list[dict[str, cp_model.IntVar]] = []
            for kind, names in [('teacher', block.teachers), ('room', block.rooms)]:
                variables: dict[str, cp_model.IntVar] = {}
                for name in names:
                    key = teacher_key(name) if kind == 'teacher' else name.casefold().strip()
                    if not school.free(kind, key, block):
                        continue
                    var = model.new_bool_var(kind)
                    variables[name] = var
                    if kind == 'teacher':
                        for year, count in Counter(day.year for day in block.dates).items():
                            annual[key, year].append((block.ue*count, var))
                    if len(groups) > 1 and not (kind == 'room' and key in ONLINE):
                        for day in block.dates:
                            interval = model.new_optional_fixed_size_interval_var(
                                block.start, block.end-block.start, var, block.label)
                            intervals[kind, key, day].append(interval)
                if not variables and len(group) == 1:
                    resource = names[0] if len(names) == 1 else 'all eligible resources'
                    raise ValueError(f'{block.label}: {kind.title()} conflict for {resource}. '
                                     'Check availability for the listed dates and time.')
                model.add(sum(variables.values()) == present)
                allocations.append(variables)
            selected.append((block, present, allocations[0], allocations[1]))
        model.add_exactly_one(choices)
    for slots in intervals.values():
        if len(slots) > 1:
            model.add_no_overlap(slots)

    # Minimize the sum of squared annual gaps divided by target UE. The linear
    # absolute gap alone ties all teachers who are still below their targets.
    costs: list[cp_model.LinearExpr] = []
    for key, terms in annual.items():
        target = school.target(key)
        gap = school.load[key] - target
        weight = max(1, round(100000 / max(target, 1)))
        if len(groups) == 1:
            # At most one term can be selected. Drop the constant gap squared.
            costs.extend(weight * units * (2*gap + units) * var for units, var in terms)
        else:
            bound = sum(units for units, _ in terms)
            delta = model.new_int_var(gap, gap+bound, 'annual_gap')
            model.add(delta == gap + sum(units*var for units, var in terms))
            square = model.new_int_var(0, max(gap**2, (gap+bound)**2), 'gap_squared')
            model.add_multiplication_equality(square, [delta, delta])
            costs.append(weight*square)
    model.minimize(sum(costs))
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.max_time_in_seconds = 6
    picks: list[Pick] = []
    status = 'EMPTY'
    for _ in range(alternatives):
        result = solver.solve(model)
        if result == cp_model.INFEASIBLE:
            if picks:
                break
            labels = ', '.join(g[0].label for g in groups[:4] if g)
            raise ValueError(f'{labels}: no conflict-free assignment at the specified time. Check teachers and rooms.')
        if result not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise ValueError('The solver could not verify a schedule. Check the course constraints and try again.')
        status = 'OPTIMAL' if result == cp_model.OPTIMAL else 'FEASIBLE'
        for block, present, teachers, rooms in selected:
            if not solver.value(present):
                continue
            teacher = next(t for t, var in teachers.items() if solver.value(var))
            room = next(r for r, var in rooms.items() if solver.value(var))
            picks.append(Pick(block, teacher, room))
            if alternatives > 1:
                if len(selected) > 1:
                    model.add(present == 0)
                elif len(teachers) > 1:
                    model.add(teachers[teacher] == 0)
                else:
                    model.add(rooms[room] == 0)
    return picks, status

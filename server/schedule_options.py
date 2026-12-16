"""Generate timetable options from validated conditions and known bookings."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path
import hashlib
import json
import sqlite3
from typing import Any, Optional, Sequence

from availability import Availability
from allocation import Block, Pick, School, allocate
from school_calendar import public_holidays
from attendance import TEACHING_ZONE

from pydantic import BaseModel, Field

from qualifications import active_profiles, directory_with_evidence, profiles, qualification_issue, teacher_key
from workbook_schedule import ONLINE, TIME_RANGE


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def time_range(value: str) -> tuple[int, int]:
    match = TIME_RANGE.fullmatch(value.strip())
    if not match:
        raise ValueError("Use a teaching time such as 09:00-12:15.")
    begin, finish = (datetime.strptime(part, "%H:%M") for part in match.groups())
    if begin >= finish:
        raise ValueError("End time must be after start time.")
    return begin.hour * 60 + begin.minute, finish.hour * 60 + finish.minute


def clock(value: int) -> str:
    return f"{value // 60:02}:{value % 60:02}"


class Conditions(BaseModel):
    language: str = Field(min_length=1, max_length=40)
    level: str = Field(pattern=r"^[ABC][12]$")
    start: date
    end: date
    frequency: int = Field(strict=True, ge=1, le=7)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    window: str = Field(max_length=32)
    duration: int = Field(strict=True, ge=15, le=720)
    ue: int = Field(strict=True, ge=1, le=24)
    room: str = Field(default="", max_length=150)
    teacher: str = Field(default="", max_length=150)
    excluded: list[date] = Field(default_factory=list, max_length=300)
    interactive: bool = False
    reference: str = Field(default="", max_length=300)


class Booking(BaseModel):
    date: date
    time: str = Field(max_length=32)
    teacher: str = Field(default="", max_length=150)
    room: str = Field(default="", max_length=150)


class Calendar(BaseModel):
    bookings: list[Booking] = Field(default_factory=list, max_length=7500)
    rooms: list[str] = Field(default_factory=list, max_length=100)
    closures: set[date] = Field(default_factory=set, max_length=500)


@dataclass(frozen=True)
class Option:
    title: str
    dates: tuple[date, ...]
    days: tuple[int, ...]
    time: str
    teacher: str
    room: str
    ue: int
    blocked: tuple[str, ...]

    def record(self) -> dict[str, object]:
        dates = [day.isoformat() for day in self.dates]
        return {
            "courses": [dict(title=self.title, dates=dates, time=self.time,
                             teacher=self.teacher, room=self.room, ue=self.ue)],
            "days": [DAYS[day - 1] for day in self.days],
            "session_count": len(dates), "total_ue": len(dates) * self.ue,
            "blockers": self.blocked,
        }


def published_bookings(database: Path, school: Optional[School] = None) -> tuple[list[Booking], Optional[dict]]:
    if not database.is_file():
        return [], None
    school = school or School()
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("BEGIN")
        tables = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        directory = directory_with_evidence(connection) if "qualification_records" in tables else None
        if "plans" not in tables:
            return [], directory
        token = active_profiles.set(directory)
        try:
            school.read(connection)
        finally:
            active_profiles.reset(token)
        return school_bookings(school), directory


def school_bookings(school: School) -> list[Booking]:
    return [Booking(date=day, time=f"{clock(start)}-{clock(end)}", **{kind: key})
            for (kind, key, day), intervals in school.busy.items() for start, end in intervals]


class Occupancy:
    def __init__(self, bookings: Sequence[Booking], availability: Optional[dict[str, Availability]] = None) -> None:
        self.availability = availability or {}
        self.slots: dict[tuple[str, str, date], list[tuple[int, int]]] = defaultdict(list)
        for booking in bookings:
            interval = time_range(booking.time)
            if booking.teacher:
                self.slots["teacher", teacher_key(booking.teacher), booking.date].append(interval)
            if booking.room and booking.room.strip().casefold() not in ONLINE:
                self.slots["room", booking.room.strip().casefold(), booking.date].append(interval)

    def free(self, kind: str, resource: str, dates: Sequence[date], start: int, end: int) -> bool:
        if not resource or (kind == "room" and resource.casefold() in ONLINE):
            return True
        key = teacher_key(resource) if kind == "teacher" else resource.casefold().strip()
        if kind == "teacher" and key in self.availability:
            if not all(self.availability[key].permits(day, start, end) for day in dates):
                return False
        return all(not any(a < end and start < b for a, b in self.slots.get((kind, key, day), ()))
                   for day in dates)


def schedule_options(conditions: Conditions, calendar: Optional[Calendar], database: Path) -> dict[str, object]:
    school = School()
    published, directory = published_bookings(database, school)
    token = active_profiles.set(directory)
    try:
        return find_options(conditions, calendar, published, school)
    finally:
        active_profiles.reset(token)


def proposal(pick: Pick, school: School) -> dict[str, object]:
    block = pick.block
    days = tuple(sorted({d.isoweekday() for d in block.dates}))
    option = Option(block.label, block.dates, days, f"{clock(block.start)}-{clock(block.end)}",
                  pick.teacher, pick.room, block.ue, ()).record()
    # Report the same calendar-year load used by the objective. Targets are not hard limits.
    language, _ = block.label.split(" ", 1)
    profile = profiles()[teacher_key(pick.teacher)]
    proof = profile["languages"][language]
    option["evidence"] = {"kind": proof.get("kind", "record"), "language": language,
                          "level": proof["level"], "limit": profile.get("limits", {}).get(language)}
    option["workload"] = []
    for year, count in sorted(Counter(d.year for d in block.dates).items()):
        key = (teacher_key(pick.teacher), year)
        option["workload"].append(dict(year=year, projected=school.load[key] + count * block.ue,
                                       target=school.target(key)))
    # Match the exact option again inside the publication transaction. This is a
    # content identifier, not authorization. Identity is verified independently.
    contents = json.dumps([teacher_key(pick.teacher), option], sort_keys=True)
    option["option_id"] = hashlib.sha256(contents.encode()).hexdigest()
    return option


def single_options(conditions: Conditions, occupancy: Occupancy, eligible: list[str],
                   rooms: list[str], closures: set[date], school: School, earliest: int) -> dict[str, object]:
    day = conditions.start
    title = f"{conditions.language} {conditions.level}"
    opening, closing = time_range(conditions.window)
    length = conditions.duration
    options: list[dict[str, object]] = []
    result = dict(conditions=conditions.model_dump(mode="json"), options=options, dashboard_checked=True)
    if day in closures:
        return dict(result, message=f"{day} is closed. Please choose another date.")
    if conditions.weekdays and day.isoweekday() not in conditions.weekdays:
        return dict(result, message=f"The weekday does not match {day}. Which date should I use?")
    if not eligible:
        issue = (f"{conditions.teacher} is not qualified for {title}." if conditions.teacher else
                 f"No teacher is verified for {title}.")
        return dict(result, message=issue + " Change the teacher or course.")
    if not rooms:
        return dict(result, message="Which room should I use? You can also say Online.")

    def propose(start: int, limit: int) -> None:
        if start < earliest:
            return
        end = start + length
        available = [r for r in rooms if occupancy.free("room", r, [day], start, end)]
        teachers = [t for t in eligible if occupancy.free("teacher", t, [day], start, end)]
        if not available or not teachers:
            return
        block = Block(title, (day,), start, end, conditions.ue, teachers, available)
        picks, status = allocate([[block]], school, alternatives=limit-len(options))
        result['solver'] = {'engine': 'CP-SAT', 'status': status}
        options.extend(proposal(pick, school) for pick in picks)

    for start in range(opening, closing - length + 1, 15):
        propose(start, 3 if closing - opening == length else len(options) + 1)
        if len(options) == 3:
            break
    if options:
        return dict(result, message="")
    reason = f"No teacher and room are free together at {conditions.window}."
    if not any(occupancy.free("teacher", t, [day], opening, opening + length) for t in eligible):
        reason = f"No qualified teacher is available at {conditions.window}."
    if len(rooms) == 1 and not occupancy.free("room", rooms[0], [day], opening, closing):
        reason = f"{rooms[0]} is booked during {conditions.window}."
    if len(eligible) == 1:
        slots = occupancy.slots.get(("teacher", teacher_key(eligible[0]), day), ())
        overlap = [b for a, b in slots if a < opening + length and opening < b]
        if overlap:
            reason = f"{eligible[0]} is booked until {clock(max(overlap))}."
    if closing - length < earliest:
        reason = "The requested start time has passed in Berlin."
    # Only offer nearby times as labelled alternatives. Keep the date, length and any named resources.
    for start in sorted(range(8 * 60, 20 * 60 + 31 - length, 15), key=lambda t: (abs(t - opening), t)):
        propose(start, len(options) + 1)
        if len(options) == 3:
            break
    return dict(result, message=reason + (" Try another time or date." if not options else " Other times:"))


def find_options(conditions: Conditions, calendar: Optional[Calendar],
                 published: Sequence[Booking], school: Optional[School] = None) -> dict[str, object]:
    school = school or School()
    start, end = conditions.start, conditions.end
    if not 0 <= (end - start).days <= 365:
        raise ValueError("Choose an inclusive date range of up to one year.")
    window_start, window_end = time_range(conditions.window)
    if conditions.duration > window_end - window_start:
        raise ValueError("The teaching duration is longer than the requested time window.")
    weekdays = conditions.weekdays
    if weekdays and (len(weekdays) != conditions.frequency or len(set(weekdays)) != len(weekdays)
                     or not all(1 <= day <= 7 for day in weekdays)):
        raise ValueError("The selected weekdays must match the requested number of sessions per week.")
    earliest = 0
    if conditions.interactive:
        if calendar is None:
            raise ValueError("The school calendar is unavailable. Try again before publishing.")
        now = datetime.now(TEACHING_ZONE)
        if start < now.date():
            raise ValueError("The date has passed in Berlin. Please enter a new date.")
        if start == now.date():
            earliest = now.hour * 60 + now.minute + int(bool(now.second or now.microsecond))
        if any(year in school.closed_years for year in range(start.year, end.year + 1)):
            raise ValueError("This school year is closed. Choose dates in an open year.")
        # Client calendars may narrow school resources, never invent a room or open a holiday.
        calendar = calendar.model_copy(update={
            "rooms": [room for room in school.rooms if room in calendar.rooms],
            "closures": calendar.closures | school.closed,
        })
    title = f"{conditions.language} {conditions.level}"
    occupancy = Occupancy([*(calendar.bookings if calendar else []), *published], school.availability)
    closures = set(conditions.excluded) | (calendar.closures if calendar else set())
    for year in range(start.year, end.year + 1):
        closures.update(public_holidays(year))
    teacher = conditions.teacher.strip()
    if conditions.interactive and teacher and teacher_key(teacher) not in profiles():
        matches = [p["name"] for p in profiles().values() if teacher.casefold() in p["name"].casefold().split()]
        if len(matches) == 1:
            teacher = matches[0]
    if teacher and teacher_key(teacher) not in profiles():
        raise ValueError("Choose an existing teacher or leave the teacher unassigned.")
    if teacher:
        teacher = profiles()[teacher_key(teacher)]["name"]
    eligible = [teacher] if teacher and not qualification_issue(teacher, title) else (
        [] if teacher else [profile["name"] for key, profile in profiles().items()
                            if not qualification_issue(key, title)])
    rooms = [conditions.room.strip()] if conditions.room.strip() else (
        sorted(set(room.strip() for room in calendar.rooms if room.strip() and room.strip().casefold() not in ONLINE))
        if calendar else [])
    if conditions.duration < conditions.ue*45:
        raise ValueError("Each UE requires 45 minutes. Increase the session duration.")
    if conditions.interactive:
        if conditions.room and conditions.room.casefold() not in ONLINE:
            rooms = [r for r in calendar.rooms if r.casefold().replace(" ", "") == conditions.room.casefold().replace(" ", "")]
            if not rooms:
                raise ValueError("Choose a room from the school directory or say Online.")
        if start == end:
            return single_options(conditions, occupancy, eligible, rooms, closures, school, earliest)
    choices = [tuple(sorted(weekdays))] if weekdays else list(
        combinations(range(1, max(5, conditions.frequency) + 1), conditions.frequency))
    candidates: list[Block] = []
    blocked: list[Option] = []
    for days in choices:
        dates = tuple(day for offset in range((end - start).days + 1)
                      if (day := start + timedelta(days=offset)).isoweekday() in days and day not in closures)
        if not dates or len(dates) > 300 or len({day.isoweekday() for day in dates}) != len(days):
            continue
        # Later starts for the same teacher and dates have identical annual cost.
        remaining = list(eligible)
        for offset in range(window_start, window_end - conditions.duration + 1, 15):
            if dates[0] == start and offset < earliest:
                continue
            finish = offset + conditions.duration
            available = [r for r in rooms if occupancy.free("room", r, dates, offset, finish)]
            if rooms and not available:
                continue
            teachers = [t for t in remaining if occupancy.free("teacher", t, dates, offset, finish)]
            if not eligible or not rooms:
                issue = f"{title} teacher required" if not eligible else "Room or delivery format required"
                blocked.append(Option(title, dates, days, f"{clock(offset)}-{clock(finish)}",
                                      "", "", conditions.ue, (issue,)))
                break
            if teachers:
                candidates.append(Block(title, dates, offset, finish, conditions.ue, teachers, available))
                remaining = [t for t in remaining if t not in teachers]
            if not remaining:
                break
    result: dict[str, Any] = dict(conditions=conditions.model_dump(mode="json"),
                                  dashboard_checked=calendar is not None, message="")
    if candidates:
        # Keep the fullest timetable before comparing workloads across weekday patterns.
        longest = max(len(b.dates) for b in candidates)
        picks, status = allocate([[b for b in candidates if len(b.dates) == longest]], school, alternatives=3)
        result.update(options=[proposal(pick, school) for pick in picks], solver=dict(engine="CP-SAT", status=status))
    else:
        result['options'] = [item.record() for item in blocked[:3]]
        if not blocked:
            result['message'] = "No option fits the date window and known bookings. Try different weekdays or a wider time window."
    return result

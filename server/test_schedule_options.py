import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from schedule_options import Calendar, Conditions, schedule_options
from schedule_preview import preview


class ScheduleOptionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.request = dict(language="English", level="C2", start="2026-10-01", end="2026-12-17",
                            frequency=2, window="08:00-12:00", duration=195, ue=4)

    def test_calendar_and_published_plan_both_remove_overlaps(self) -> None:
        with TemporaryDirectory() as folder:
            database = Path(folder) / "plans.sqlite"
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE plans (payload TEXT)")
                db.execute("INSERT INTO plans VALUES (?)", (json.dumps(dict(status="published", sessions=[
                    dict(id="existing", start="2026-10-09T08:00", end="2026-10-09T12:00", room="R1")
                ])),))
            calendar = Calendar.model_validate(dict(rooms=["R1"], closures=["2026-11-02"], bookings=[
                dict(date="2026-10-07", time="08:00-12:00", room="R1")
            ]))
            results = schedule_options(Conditions.model_validate(self.request), calendar, database)
        self.assertTrue(results["dashboard_checked"])
        self.assertEqual(len(results["options"]), 3)
        for option in results["options"]:
            course = option["courses"][0]
            dates = course["dates"]
            self.assertTrue(all("2026-10-01" <= day <= "2026-12-17" for day in dates))
            self.assertTrue({"2026-10-07", "2026-10-09", "2026-11-02"}.isdisjoint(dates))
            self.assertEqual(course["teacher"], "")
            self.assertIn("English C2 teacher required", option["blockers"])
            self.assertEqual(len(option["days"]), 2)
            self.assertEqual(option["total_ue"], len(dates) * 4)

    def test_forced_days_with_no_room_available_has_no_option(self) -> None:
        with TemporaryDirectory() as folder:
            request = Conditions.model_validate(self.request | {"weekdays": [1, 3], "room": "R1"})
            calendar = Calendar.model_validate(dict(rooms=["R1"], bookings=[
                dict(date="2026-10-07", time="08:00-12:00", room="R1")
            ]))
            self.assertEqual(schedule_options(request, calendar, Path(folder) / "none")["options"], [])

    def test_preview_rejects_out_of_range_model_output_and_detects_conflict(self) -> None:
        course = dict(title="English C2", ue=4, teacher="2", room="R1",
                      time="08:00-11:15", dates=["2026-12-18"])
        with self.assertRaisesRegex(ValueError, "outside"):
            preview(dict(patterns=[course], model=True, bounds={"start":"2026-10-01","end":"2026-12-17"}))
        response = preview(dict(patterns=[course | {"dates": ["2026-12-17"]}], model=True, calendar={
            "bookings": [dict(date="2026-12-17", time="09:00-10:00", room="R1")]
        }))
        self.assertEqual(response["courses"][0]["teacher"], "")
        self.assertIn("already booked", response["blockers"][0])


if __name__ == "__main__":
    unittest.main()

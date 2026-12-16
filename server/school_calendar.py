"""Planbar's Baden-Württemberg public holiday calendar, in local teaching dates."""
from datetime import date, timedelta
from functools import lru_cache

from dateutil.easter import easter


# https://im.baden-wuerttemberg.de/de/service/feiertage
# Additional school closures and example school breaks are handled separately.
@lru_cache(maxsize=128)
def public_holidays(year: int) -> dict[date, str]:
    sunday = easter(year)
    return {
        date(year, 1, 1): "New Year's Day",
        date(year, 1, 6): 'Epiphany',
        sunday - timedelta(days=2): 'Good Friday',
        sunday + timedelta(days=1): 'Easter Monday',
        date(year, 5, 1): 'Labour Day',
        sunday + timedelta(days=39): 'Ascension',
        sunday + timedelta(days=50): 'Whit Monday',
        sunday + timedelta(days=60): 'Corpus Christi',
        date(year, 10, 3): 'German Unity Day',
        date(year, 11, 1): 'All Saints',
        date(year, 12, 25): 'Christmas Day',
        date(year, 12, 26): 'Boxing Day',
    }


def is_public_holiday(day: date) -> bool:
    return day in public_holidays(day.year)


def dashboard_holidays() -> dict[str, str]:
    """The Create form supports 2000–2099. Keep Dashboard's next holidays in date order."""
    return {day.isoformat(): name for year in range(2000, 2100)
            for day, name in sorted(public_holidays(year).items())}

from datetime import date, datetime, timedelta, timezone


def shanghai_today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def calendar_date(value):
    if not isinstance(value, str):
        raise ValueError("请输入有效日期。")
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value or result.year >= date.max.year:
            raise ValueError
    except ValueError:
        raise ValueError("请输入 YYYY-MM-DD 格式的有效日期。") from None
    return result


def monday(day):
    return day - timedelta(days=day.weekday())


def shift_date(week_start, day):
    return (calendar_date(week_start) + timedelta(days=day)).isoformat() if week_start else None

"""Shared normalizers for extracted dates, salaries and locations."""
from __future__ import annotations

import datetime
import re
from typing import Any, Optional


def normalize_date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    candidate = text.replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(candidate).date().isoformat()
    except ValueError:
        pass
    dutch = {
        "januari": "January", "februari": "February", "maart": "March",
        "april": "April", "mei": "May", "juni": "June", "juli": "July",
        "augustus": "August", "september": "September", "oktober": "October",
        "november": "November", "december": "December",
    }
    lowered = text.lower()
    for nl, en in dutch.items():
        lowered = lowered.replace(nl, en.lower())
    text_for_formats = lowered if lowered != text.lower() else text
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(text_for_formats[:40], fmt).date().isoformat()
        except ValueError:
            continue
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(text[:40], fmt).date().isoformat()
        except ValueError:
            continue
    match = re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", text)
    if match:
        for fmt in ("%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.datetime.strptime(match.group(0), fmt).date().isoformat()
            except ValueError:
                continue
    return text


def normalize_salary_range(
    *,
    currency: Any = "",
    minimum: Any = None,
    maximum: Any = None,
    value: Any = None,
    period: Any = "",
    raw_range: Any = "",
) -> str:
    current = str(currency or "").strip()
    lo = "" if minimum is None else str(minimum).strip()
    hi = "" if maximum is None else str(maximum).strip()
    single = "" if value is None else str(value).strip()
    salary = str(raw_range or "").strip()
    if not salary:
        prefix = "€ " if current == "EUR" else (current + " " if current else "")
        if lo and hi:
            salary = prefix + lo + " - " + hi
        elif lo or hi:
            salary = prefix + (lo or hi)
        elif single:
            salary = prefix + single
    unit = str(period or "").strip()
    if salary and unit and unit.lower() not in salary.lower():
        salary = salary + " " + unit
    return salary.strip()


def normalize_location(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())

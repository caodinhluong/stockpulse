from __future__ import annotations

from datetime import date, datetime
import os
from zoneinfo import ZoneInfo


def business_timezone() -> ZoneInfo:
    return ZoneInfo(os.getenv("BUSINESS_TIMEZONE") or "Asia/Ho_Chi_Minh")


def business_today() -> date:
    """The calendar day it is at the warehouse. Containers run in UTC, which is still yesterday until 07:00 there."""
    return datetime.now(business_timezone()).date()

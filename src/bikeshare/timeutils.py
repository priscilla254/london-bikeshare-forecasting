"""Timestamp helpers. Everything in this project is stored in UTC."""

from datetime import datetime

import pandas as pd


def as_utc(value: datetime | str | pd.Timestamp) -> pd.Timestamp:
    """Return a UTC Timestamp. Naive input is assumed to already be UTC."""
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")

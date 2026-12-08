from datetime import date
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

# Extra holidays for the held-out Oct-Dec 2024 period. VERIFY the dates and keep identical to the notebook.
EXTRA_HOLIDAYS = ("2024-10-02", "2024-10-12", "2024-10-31", "2024-11-01", "2024-12-25")


def load_holidays(path: str | Path, extra: Iterable[str] = EXTRA_HOLIDAYS) -> set[date]:
    df = pd.read_csv(path, parse_dates=["date"])
    return set(df["date"].dt.date) | {pd.Timestamp(d).date() for d in extra}


def calendar_features(idx_ist: pd.DatetimeIndex, holidays: set[date]) -> np.ndarray:
    """(n, 5): hour sin/cos, weekday sin/cos, holiday flag. idx_ist must be in Asia/Kolkata."""
    h, d = np.asarray(idx_ist.hour), np.asarray(idx_ist.dayofweek)
    hol = np.array([x in holidays for x in idx_ist.date], dtype=float)
    return np.column_stack([np.sin(2 * np.pi * h / 24), np.cos(2 * np.pi * h / 24),
                            np.sin(2 * np.pi * d / 7), np.cos(2 * np.pi * d / 7), hol]).astype(np.float32)

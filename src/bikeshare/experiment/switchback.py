"""STUB (SIMULATED experiment): switchback design to handle interference.

Bikes are shared across areas, so treating one area changes stock in its
neighbours. Instead of splitting areas into treatment and control, a
switchback turns the (simulated) incentive on and off for the whole city in
randomised time blocks, and compares blocks. Block length trades off
carry-over between blocks against the number of blocks.
"""

import pandas as pd


def assign_blocks(start: pd.Timestamp, end: pd.Timestamp, block_hours: int = 2, seed: int = 0):
    """Return a randomised on/off schedule of time blocks between start and end."""
    raise NotImplementedError("Switchback design is not built yet.")

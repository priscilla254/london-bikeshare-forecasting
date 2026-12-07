"""STUB (SIMULATED experiment): power and sample size with clustering."""


def required_area_hours(
    baseline_rate: float, min_detectable_effect: float, icc: float, alpha: float = 0.05
) -> int:
    """Area-hours needed per arm, inflated by the design effect 1 + (m - 1) * icc."""
    raise NotImplementedError("Power analysis is not built yet.")

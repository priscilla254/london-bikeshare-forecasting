"""STUB: a SIMULATED incentive experiment. No real intervention exists.

Question: would offering riders a credit to return bikes to low-stock areas
reduce the share of area-hours with no bikes?

Because nothing is actually offered to anyone, the treatment effect is injected
by us into the collected data. The experiment therefore validates the *method*
(design, power, analysis), not whether a real incentive would work.

Plan
----
- `power`: sample size and power, accounting for clustering (area-hours
  within the same area are correlated).
- `simulate`: inject a known effect into treated area-hours.
- `analysis`: effect size with a confidence interval, CUPED variance
  reduction, A/A tests (false-positive rate) and a peeking demo (why checking
  results early inflates false positives).
- `switchback`: randomise over time blocks rather than areas, because bikes
  move between areas, so treating one area affects its neighbours
  (interference).

Primary metric: share of area-hours with no bikes available.
"""

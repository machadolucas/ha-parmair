"""Whether a sensor that should follow the house has stopped moving (pure module).

A CO2 transmitter that lost its power or its signal wire still gives a number,
so nothing else notices. Two years of data from a dead one and a working one,
as hourly means over any seven days, without the 5 % most extreme hours:

* dead: never more than 16 ppm between the highest and the lowest hour;
* working: never less than 78 ppm, not even with nobody home.

The extremes are left out because a dead sensor still jumps now and then, e.g.
to zero while the unit restarts.
"""

from __future__ import annotations

from collections.abc import Sequence

WINDOW_DAYS = 7
MIN_HOURS = 5 * 24
FLAT_BELOW_PPM = 30.0


def spread(hourly_means: Sequence[float]) -> float | None:
    """How far the hours lie apart, or ``None`` with too few of them to tell."""
    if len(hourly_means) < MIN_HOURS:
        return None
    ordered = sorted(hourly_means)
    cut = len(ordered) // 20
    return ordered[-1 - cut] - ordered[cut]

"""Which reads to believe right after a write (pure module — no Home Assistant imports).

The unit needs a moment to apply a write: usually under a second, sometimes a
little more. A read in that moment still answers with the value from before.
Published, it flipped the boost switch back for 0.3 s, and automations acted on
the flip.

So a read that shows a value from *before* a recent write isn't believed until
``HOLD_S`` have passed. Any other value is news and counts at once: a manual
speed turns ``control_state`` into 9, and a start takes ``power_state`` from 2
to 3.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# The real unit took a bit over 1 s in the slowest cases; a read 2.3 s after a
# write was always right.
HOLD_S = 6.0

type Value = float | int | None


@dataclass(frozen=True, slots=True)
class _Hold:
    value: Value
    before: frozenset[Value]
    until: float


class WriteHolds:
    """The values written in the last few seconds, by register key.

    Times are seconds on any clock that only runs forward.
    """

    def __init__(self) -> None:
        self._holds: dict[str, _Hold] = {}

    def written(self, key: str, value: Value, before: Value, now: float) -> None:
        """Note that ``key`` was set to ``value`` and showed ``before`` until now."""
        old = {before}
        previous = self._holds.get(key)
        if previous is not None and now < previous.until:
            # Two quick writes: the unit may not even have applied the first.
            old |= previous.before | {previous.value}
        self._holds[key] = _Hold(value, frozenset(old - {value}), now + HOLD_S)

    def settle(
        self, read: Mapping[str, Value], began: float
    ) -> tuple[dict[str, Value], float | None]:
        """The values of a read that began at ``began``, minus the ones it saw too early.

        Also returns when a new read is sure to show the truth, or ``None`` when
        this one already did.
        """
        values = dict(read)
        ask_again: float | None = None
        for key, hold in self._holds.items():
            if key in values and began < hold.until and values[key] in hold.before:
                values[key] = hold.value
                ask_again = hold.until if ask_again is None else max(ask_again, hold.until)
        return values, ask_again

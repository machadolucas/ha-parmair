"""Daily check that the unit's CO2 sensor still measures something.

Reads the sensor's own long-term statistics, so it needs no storage and knows
the last week right after a restart. Without a recorder, or with the sensor
disabled or excluded from it, there is simply nothing to check.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import CONF_CO2_OFFSET, DEFAULT_CO2_OFFSET, DOMAIN, ISSUE_CO2_FLAT
from .coordinator import ParmairConfigEntry, issue_id
from .flat_signal import FLAT_BELOW_PPM, WINDOW_DAYS, spread

_LOGGER = logging.getLogger(__name__)

# After a restart the recorder has better things to do first.
FIRST_CHECK = timedelta(minutes=10)
CHECK_EVERY = timedelta(days=1)


@callback
def async_start(hass: HomeAssistant, entry: ParmairConfigEntry) -> None:
    """Check once soon and then every day, until the entry unloads."""

    async def _check(_now: datetime) -> None:
        try:
            await async_check(hass, entry)
        except Exception:  # noqa: BLE001 - a hint only, it must never disturb anything
            _LOGGER.debug("Parmair CO2 check failed", exc_info=True)

    entry.async_on_unload(async_call_later(hass, FIRST_CHECK, _check))
    entry.async_on_unload(async_track_time_interval(hass, _check, CHECK_EVERY))


async def async_check(hass: HomeAssistant, entry: ParmairConfigEntry) -> None:
    """Raise or clear the repair for a CO2 value that no longer moves."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_co2")
    if entity_id is None or "recorder" not in hass.config.components:
        return
    # Not at the top: the recorder is optional here, and loaded by now if it runs.
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    now = dt_util.utcnow()
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        now - timedelta(days=WINDOW_DAYS),
        now,
        {entity_id},
        "hour",
        None,
        {"mean"},
    )
    means = [mean for row in rows.get(entity_id, []) if (mean := row.get("mean")) is not None]
    moved = spread(means)
    if moved is None:
        return  # too little data says nothing either way
    if moved >= FLAT_BELOW_PPM:
        ir.async_delete_issue(hass, DOMAIN, issue_id(ISSUE_CO2_FLAT, entry.entry_id))
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(ISSUE_CO2_FLAT, entry.entry_id),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CO2_FLAT,
        translation_placeholders={
            "sensor": entity_id,
            "days": str(WINDOW_DAYS),
            "offset": str(entry.options.get(CONF_CO2_OFFSET) or DEFAULT_CO2_OFFSET),
        },
    )

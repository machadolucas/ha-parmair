"""The repair for a CO2 sensor that stopped reacting, against a real recorder."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.parmair.co2_check import async_check
from custom_components.parmair.const import DOMAIN, ISSUE_CO2_FLAT
from custom_components.parmair.coordinator import issue_id


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Shadow the package fixture: the recorder has to exist before ``hass``."""
    yield


async def _import(
    hass: HomeAssistant, entity_id: str, hours: int, mean: Callable[[int], float]
) -> None:
    """Hourly means for the last ``hours`` complete hours, the newest at index 0."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    async_import_statistics(
        hass,
        {
            "statistic_id": entity_id,
            "source": "recorder",
            "name": None,
            "unit_of_measurement": "ppm",
            "unit_class": "unitless",
            "has_sum": False,
            "mean_type": StatisticMeanType.ARITHMETIC,
        },
        [
            {"start": now - timedelta(hours=age), "mean": mean(age), "min": 0.0, "max": 0.0}
            for age in range(hours, 0, -1)
        ],
    )
    await async_wait_recording_done(hass)


def _issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id(ISSUE_CO2_FLAT, entry.entry_id))


@pytest.fixture
async def sensor(hass: HomeAssistant, async_setup_integration, rexo120_bank):
    entry, _fake = await async_setup_integration(rexo120_bank)
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_co2")
    assert entity_id is not None
    return entry, entity_id


async def test_a_flat_week_raises_the_notice_and_a_lively_day_clears_it(hass, sensor) -> None:
    entry, entity_id = sensor
    await _import(hass, entity_id, 200, lambda age: 490.0 + age % 7)

    await async_check(hass, entry)

    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_placeholders == {"sensor": entity_id, "days": "7", "offset": "-480"}

    await _import(hass, entity_id, 30, lambda age: 500.0 + 12 * age)
    await async_check(hass, entry)
    assert _issue(hass, entry) is None


async def test_a_new_installation_says_nothing(hass, sensor) -> None:
    entry, entity_id = sensor
    await _import(hass, entity_id, 100, lambda age: 490.0)

    await async_check(hass, entry)

    assert _issue(hass, entry) is None


async def test_the_check_runs_by_itself_and_stops_with_the_entry(hass, freezer, sensor) -> None:
    entry, entity_id = sensor
    await _import(hass, entity_id, 200, lambda age: 490.0)

    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert _issue(hass, entry) is not None

    ir.async_delete_issue(hass, DOMAIN, issue_id(ISSUE_CO2_FLAT, entry.entry_id))
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(days=1, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, entry) is None


async def test_a_disabled_sensor_is_not_checked(hass, sensor) -> None:
    entry, entity_id = sensor
    await _import(hass, entity_id, 200, lambda age: 490.0)
    er.async_get(hass).async_remove(entity_id)

    await async_check(hass, entry)

    assert _issue(hass, entry) is None

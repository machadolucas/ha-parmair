"""A register block that stops answering while the rest of the unit still does."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.parmair.const import (
    DOMAIN,
    ISSUE_ACTIVE_ALARM,
    ISSUE_CONNECTION_LOST,
    ISSUE_FILTER_CHANGE_DUE,
    ISSUE_VALUES_MISSING,
)
from custom_components.parmair.coordinator import issue_id

FRESH_AIR = "sensor.parmair_fresh_air_temperature"
SUPPLY_TARGET = "climate.parmair_supply_temperature"


@pytest.fixture
async def unit(hass: HomeAssistant, freezer, async_setup_integration, rexo120_bank):
    entry, fake = await async_setup_integration(rexo120_bank)
    return entry, entry.runtime_data, fake


async def _poll(coordinator, freezer, seconds: float) -> None:
    """Poll every 10 s for ``seconds``."""
    for _ in range(round(seconds / 10)):
        freezer.tick(timedelta(seconds=10))
        await coordinator.async_refresh()


def _issue(hass: HomeAssistant, entry, base: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id(base, entry.entry_id))


async def test_a_block_that_keeps_failing_goes_unavailable(hass, freezer, unit) -> None:
    """A frozen outdoor temperature must not look like a reading: frost rules use it."""
    entry, coordinator, fake = unit
    block = coordinator._find_block("fresh_air_temperature")
    fake.fail_reads_at = {block.address}

    await _poll(coordinator, freezer, 110)
    assert hass.states.get(FRESH_AIR).state == "25.4"  # one bad minute is routine
    assert _issue(hass, entry, ISSUE_VALUES_MISSING) is None

    await _poll(coordinator, freezer, 30)
    assert hass.states.get(FRESH_AIR).state == "unavailable"
    assert hass.states.get(SUPPLY_TARGET).state != "unavailable"
    issue = _issue(hass, entry, ISSUE_VALUES_MISSING)
    assert issue is not None
    assert "fresh air temperature" in issue.translation_placeholders["values"]

    fake.fail_reads_at = set()
    await _poll(coordinator, freezer, 10)
    assert hass.states.get(FRESH_AIR).state == "25.4"
    assert _issue(hass, entry, ISSUE_VALUES_MISSING) is None


async def test_a_block_that_answers_now_and_then_stays(hass, freezer, unit) -> None:
    entry, coordinator, fake = unit
    block = coordinator._find_block("fresh_air_temperature").address

    for _ in range(4):
        fake.fail_reads_at = {block}
        await _poll(coordinator, freezer, 90)
        fake.fail_reads_at = set()
        await _poll(coordinator, freezer, 10)

    assert hass.states.get(FRESH_AIR).state == "25.4"
    assert _issue(hass, entry, ISSUE_VALUES_MISSING) is None


async def test_a_lost_unit_is_reported_as_lost_only(hass, freezer, unit) -> None:
    entry, coordinator, fake = unit
    fake.fail_all = True

    await _poll(coordinator, freezer, 200)

    assert _issue(hass, entry, ISSUE_CONNECTION_LOST) is not None
    assert _issue(hass, entry, ISSUE_VALUES_MISSING) is None


async def test_values_that_were_lost_with_the_unit_are_not_shown_as_fresh(
    hass, freezer, unit
) -> None:
    """The unit is back, but one block isn't: its values are from before the outage."""
    entry, coordinator, fake = unit
    fake.fail_all = True
    await _poll(coordinator, freezer, 200)

    fake.fail_all = False
    fake.fail_reads_at = {coordinator._find_block("fresh_air_temperature").address}
    await _poll(coordinator, freezer, 10)

    assert hass.states.get(FRESH_AIR).state == "unavailable"
    assert _issue(hass, entry, ISSUE_VALUES_MISSING) is not None


async def test_an_open_filter_or_alarm_notice_survives_missing_values(hass, freezer, unit) -> None:
    entry, coordinator, fake = unit
    fake.bank[1205] = 0  # filter due
    fake.bank[1005] = 1  # summary alarm
    await _poll(coordinator, freezer, 10)
    assert _issue(hass, entry, ISSUE_FILTER_CHANGE_DUE) is not None
    assert _issue(hass, entry, ISSUE_ACTIVE_ALARM) is not None

    fake.fail_reads_at = {
        coordinator._find_block(key).address
        for key in ("filter_state", "alarm_state", "summary_alarm")
    }
    await _poll(coordinator, freezer, 200)

    assert _issue(hass, entry, ISSUE_FILTER_CHANGE_DUE) is not None
    assert _issue(hass, entry, ISSUE_ACTIVE_ALARM) is not None


async def test_ending_a_boost_without_a_home_reading_goes_home(hass, freezer, unit) -> None:
    """Away would cut the ventilation of an occupied house."""
    _entry, coordinator, fake = unit
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.parmair_boost"}, blocking=True
    )
    fake.writes.clear()
    coordinator.data["home_state"] = None

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.parmair_boost"}, blocking=True
    )

    assert fake.writes == [(1185, 2)]


async def test_missing_values_do_not_end_our_claim_on_a_boost(hass, freezer, unit) -> None:
    _entry, coordinator, fake = unit
    coordinator._cooking_boost_owner = True
    fake.bank[1201] = 1
    await _poll(coordinator, freezer, 10)
    assert coordinator._cooking_boost_confirmed is True

    fake.fail_reads_at = {coordinator._find_block("boost_active").address}
    await _poll(coordinator, freezer, 200)

    assert coordinator._cooking_boost_owner is True

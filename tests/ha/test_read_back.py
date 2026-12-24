"""A read right after a write: the unit may not have applied it yet.

The real unit usually applies a write within a second, sometimes in a little
more. The switch then flipped back for 0.3 s and automations acted on it (nine
times in a week).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import FakeModbusClient
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_state_change_event
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.parmair.coordinator import ParmairCoordinator

BOOST = "switch.parmair_boost"
CONTROL_STATE = "sensor.parmair_control_state"
CONTROL_ADDR = 1185
FAN_SPEED_ADDR = 1186


@pytest.fixture
async def unit(
    hass: HomeAssistant, freezer, async_setup_integration, rexo120_bank: dict[int, int]
) -> tuple[ParmairCoordinator, FakeModbusClient]:
    entry: MockConfigEntry
    entry, fake = await async_setup_integration(rexo120_bank)
    return entry.runtime_data, fake


async def _pass(hass: HomeAssistant, freezer, seconds: float) -> None:
    """Let ``seconds`` go by in small steps, so every timer fires when it is due."""
    await hass.async_block_till_done()
    for _ in range(round(seconds * 10)):
        freezer.tick(timedelta(milliseconds=100))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def _shown(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Every state ``entity_id`` takes from now on, the current one first."""
    seen = [hass.states.get(entity_id).state]

    def changed(event) -> None:
        if event.data["new_state"].state != seen[-1]:
            seen.append(event.data["new_state"].state)

    async_track_state_change_event(hass, [entity_id], changed)
    return seen


async def _switch(hass: HomeAssistant, action: str) -> None:
    await hass.services.async_call("switch", action, {"entity_id": BOOST}, blocking=True)


async def test_a_slow_unit_does_not_flip_the_switch_back(hass, freezer, unit) -> None:
    _coordinator, fake = unit
    fake.lag = 1.4  # the verify-read after 1 s is too early
    shown = _shown(hass, BOOST)

    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 20)
    await _switch(hass, "turn_off")
    await _pass(hass, freezer, 20)

    assert shown == ["off", "on", "off"]
    assert fake.bank[CONTROL_ADDR] == 2


async def test_a_poll_right_after_the_write_is_too_early_as_well(hass, freezer, unit) -> None:
    coordinator, fake = unit
    fake.lag = 1.4
    shown = _shown(hass, BOOST)

    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 0.6)
    await coordinator.async_refresh()

    assert shown == ["off", "on"]


async def test_two_quick_writes_never_show_the_first_state_again(hass, freezer, unit) -> None:
    """Off, then away: the unit may still answer "boost" after the second write."""
    coordinator, fake = unit
    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 10)
    fake.lag = 1.8
    boost, state = _shown(hass, BOOST), _shown(hass, CONTROL_STATE)

    await _switch(hass, "turn_off")
    await _pass(hass, freezer, 0.5)
    await coordinator.async_write("control_state", 1)
    await _pass(hass, freezer, 20)

    assert boost == ["on", "off"]
    assert state == ["boost", "home", "away"]


async def test_a_refused_write_shows_the_truth_after_a_few_seconds(hass, freezer, unit) -> None:
    _coordinator, fake = unit
    fake.lag = 3600.0  # never applied
    shown = _shown(hass, BOOST)

    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 5)
    assert shown == ["off", "on"]
    await _pass(hass, freezer, 2)
    assert shown == ["off", "on", "off"]


async def test_a_new_value_counts_at_once(hass, freezer, unit) -> None:
    """Automations set a manual speed 5 s after a boost ends: that is news, not an old value."""
    coordinator, fake = unit
    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 10)
    state = _shown(hass, CONTROL_STATE)

    await _switch(hass, "turn_off")
    await _pass(hass, freezer, 3)
    await coordinator.async_write("speed_control", 3)
    await _pass(hass, freezer, 1.2)

    assert state == ["boost", "home", "manual"]


async def test_a_normal_write_needs_only_one_extra_read(hass, freezer, unit) -> None:
    coordinator, fake = unit
    block = coordinator._find_block("boost_active").address
    fake.read_log.clear()

    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 9)  # below the 10 s poll interval

    assert [address for address, _count in fake.read_log].count(block) == 1


async def test_an_early_read_is_repeated_before_the_next_poll(hass, freezer, unit) -> None:
    """The fan speed comes with the same block and isn't predicted by the write."""
    coordinator, fake = unit
    await _switch(hass, "turn_on")
    fake.bank[FAN_SPEED_ADDR] = 5
    await _pass(hass, freezer, 11)
    assert coordinator.data["fan_speed_state"] == 5
    coordinator.update_interval = timedelta(minutes=5)
    fake.lag = 1.4

    await _switch(hass, "turn_off")
    await _pass(hass, freezer, 8)

    assert coordinator.data["fan_speed_state"] == 3


async def test_a_write_during_the_repeated_read_verifies_both_blocks(hass, freezer, unit) -> None:
    coordinator, fake = unit
    coordinator.update_interval = timedelta(minutes=5)
    boost_block = coordinator._find_block("boost_active").address
    target_block = coordinator._find_block("supply_temperature_target").address
    assert boost_block != target_block
    fake.lag = 1.4
    real_read = fake.read_block

    async def write_lands_during_the_read(address: int, count: int) -> list[int]:
        raw = await real_read(address, count)
        if address == boost_block:
            fake.read_block = real_read
            await coordinator.async_write("supply_temperature_target", 19.5)
        return raw

    fake.read_block = write_lands_during_the_read
    fake.read_log.clear()
    await _switch(hass, "turn_on")
    await _pass(hass, freezer, 10)

    read = [address for address, _count in fake.read_log]
    assert read.count(target_block) == 2  # too early once as well, then right
    assert read.count(boost_block) >= 2
    assert coordinator.data["supply_temperature_target"] == 19.5
    assert coordinator.data["boost_active"] == 1
    assert coordinator._verify_cancel is None
    assert not coordinator._pending_verify

"""Renaming an entity must not restart it.

Core changes the entity_id in place for classes that define
``async_entity_id_changed``. Other classes are removed and added again, which
Core stops doing in 2027.11.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

from conftest import FakeModbusClient
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import Entity
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.parmair.const import (
    CONF_CAPABILITIES,
    CONF_COOKING_SENSORS,
    CONF_REGISTER_MAP,
    DOMAIN,
    SIGNAL_COOKING_UPDATE,
)


async def test_every_entity_is_renamed_in_place(
    hass: HomeAssistant,
    rexo120_bank: dict[int, int],
    rexo120_capabilities_dict: dict[str, Any],
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "192.168.101.56",
            CONF_PORT: 502,
            CONF_REGISTER_MAP: "v1_87",
            CONF_CAPABILITIES: rexo120_capabilities_dict,
        },
        options={CONF_COOKING_SENSORS: ["sensor.test_voc"]},
        title="Parmair",
    )
    fake_client = FakeModbusClient(rexo120_bank)
    with (
        patch("custom_components.parmair.modbus.create_client", return_value=fake_client),
        patch.object(Entity, "entity_registry_enabled_default", True),
    ):
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    before = {
        known.unique_id: hass.states.get(known.entity_id).state
        for known in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert len(before) > 80

    with patch.object(
        Entity, "_async_readd_on_entity_id_change", AsyncMock(), create=True
    ) as added_again:
        for known in er.async_entries_for_config_entry(registry, entry.entry_id):
            registry.async_update_entity(
                known.entity_id, new_entity_id=f"{known.entity_id}_renamed"
            )
        await hass.async_block_till_done()

    assert not added_again.called
    after = {
        known.unique_id: hass.states.get(known.entity_id).state
        for known in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert after == before

    # The renamed entities still listen: to the detector, and to a user.
    with patch.object(type(entry.runtime_data), "cooking_active", True):
        async_dispatcher_send(hass, SIGNAL_COOKING_UPDATE.format(entry.entry_id))
        await hass.async_block_till_done()
        detected = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{entry.entry_id}_cooking_detected"
        )
        assert detected.endswith("_renamed")
        assert hass.states.get(detected).state == "on"
    dwell = registry.async_get_entity_id(
        "number", DOMAIN, f"{entry.entry_id}_summer_auto_on_minutes"
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": dwell, "value": 45}, blocking=True
    )
    assert entry.runtime_data.summer_auto_params.on_dwell_min == 45

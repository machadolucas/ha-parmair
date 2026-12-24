"""Parmair MAC binary_sensor platform.

One frozen :class:`ParmairBinarySensorDescription` per boolean register and a
single generic :class:`ParmairBinarySensor` entity. Several descriptions'
``key`` (used for the unique id and translation, per ``strings.json``) don't
match the register that actually backs them — e.g. ``home`` reads
``home_state``, ``alarm`` reads ``summary_alarm``, ``filter_change_required``
reads ``filter_state`` — so ``register_key`` carries the real register key
and defaults to ``key`` when they're the same.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import ParmairConfigEntry, ParmairCoordinator
from .entity import ParmairCookingEntity, ParmairEntity
from .registers import REGISTER_MAPS


@dataclass(frozen=True, kw_only=True)
class ParmairBinarySensorDescription(BinarySensorEntityDescription):
    """Extra fields layered onto :class:`BinarySensorEntityDescription`."""

    # The register key backing this entity, when it differs from `key`
    # (unique_id/translation_key). Defaults to `key` in __post_init__.
    register_key: str | None = None
    # Custom on/off rule for registers where raw 1 doesn't mean "on"
    # (filter_change_required is "on" when filter_state == 0).
    is_on_fn: Callable[[float | int], bool] | None = None

    def __post_init__(self) -> None:
        if self.register_key is None:
            object.__setattr__(self, "register_key", self.key)


BINARY_SENSOR_DESCRIPTIONS: tuple[ParmairBinarySensorDescription, ...] = (
    ParmairBinarySensorDescription(
        key="defrosting",
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    ParmairBinarySensorDescription(
        key="home",
        device_class=BinarySensorDeviceClass.PRESENCE,
        register_key="home_state",
    ),
    ParmairBinarySensorDescription(
        key="boost_active",
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    ParmairBinarySensorDescription(
        key="fireplace_active",
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    ParmairBinarySensorDescription(
        key="filter_change_required",
        device_class=BinarySensorDeviceClass.PROBLEM,
        register_key="filter_state",
        is_on_fn=lambda value: value == 0,
    ),
    ParmairBinarySensorDescription(
        key="alarm",
        device_class=BinarySensorDeviceClass.PROBLEM,
        register_key="summary_alarm",
    ),
    ParmairBinarySensorDescription(
        key="boost_switch_input",
    ),
    ParmairBinarySensorDescription(
        key="home_switch_input",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    ParmairBinarySensorDescription(
        key="fireplace_switch_input",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    ParmairBinarySensorDescription(
        key="io_initialized",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


class ParmairBinarySensor(ParmairEntity, BinarySensorEntity):
    """One register-backed Parmair boolean sensor."""

    entity_description: ParmairBinarySensorDescription

    def __init__(
        self, coordinator: ParmairCoordinator, description: ParmairBinarySensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def register_value(self) -> float | int | None:
        """Override: reads ``register_key``, which may differ from ``key``."""
        if self.coordinator.data is None:
            return None
        description = self.entity_description
        return self.coordinator.data.get(description.register_key or description.key)

    @property
    def is_on(self) -> bool | None:
        value = self.register_value
        if value is None:
            return None
        if self.entity_description.is_on_fn is not None:
            return self.entity_description.is_on_fn(value)
        return value == 1


class ParmairCookingDetectedBinarySensor(ParmairCookingEntity, BinarySensorEntity):
    """Whether the adaptive multi-sensor cooking detector currently holds a detection.

    Purely dispatcher-driven (see ``coordinator.async_setup_cooking``/
    ``_handle_cooking_result``); availability comes from
    :class:`~.entity.ParmairCookingEntity`. It writes only when a detection
    starts or ends, so its attributes show what the detector saw at that moment.
    The live ones are on the score sensor.
    """

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    # The score has its own recorded sensor. ``threshold`` only moves with the
    # sensitivity setting, so it stays in history as context.
    _unrecorded_attributes = frozenset({"score", "onset_score", "sensors"})

    def __init__(self, coordinator: ParmairCoordinator) -> None:
        super().__init__(coordinator, "cooking_detected")

    @property
    def is_on(self) -> bool:
        return self.coordinator.cooking_active

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return {
            "score": round(self.coordinator.cooking_score, 2),
            **self.coordinator.cooking_details(),
        }

    @callback
    def _handle_cooking_update(self) -> None:
        shown = self.hass.states.get(self.entity_id)
        if shown is None or (shown.state == STATE_ON) != self.is_on:
            super()._handle_cooking_update()


async def async_setup_entry(
    hass: HomeAssistant, entry: ParmairConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up binary_sensor entities for the registers this unit actually has."""
    coordinator = entry.runtime_data
    register_map = REGISTER_MAPS[coordinator.register_map_name]
    included = coordinator.capabilities.included_keys(register_map)

    entities: list[BinarySensorEntity] = [
        ParmairBinarySensor(coordinator, description)
        for description in BINARY_SENSOR_DESCRIPTIONS
        if description.register_key in included
    ]
    if coordinator.cooking_configured:
        entities.append(ParmairCookingDetectedBinarySensor(coordinator))
    async_add_entities(entities)

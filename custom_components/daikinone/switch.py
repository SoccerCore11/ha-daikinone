from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from custom_components.daikinone import DOMAIN, DaikinOneData
from custom_components.daikinone.client.models import (
    DaikinThermostat,
    DaikinThermostatCapability,
    DaikinThermostatMode,
)
from custom_components.daikinone.const import CONF_OPTION_ENTITY_UID_SCHEMA_VERSION_KEY
from custom_components.daikinone.entity import DaikinOneEntity


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up emergency heat switches for supported thermostats."""
    data: DaikinOneData = hass.data[DOMAIN]
    entities = [
        DaikinOneEmergencyHeatSwitch(
            description=SwitchEntityDescription(
                key="emergency_heat",
                translation_key="emergency_heat",
                has_entity_name=True,
            ),
            data=data,
            thermostat=thermostat,
        )
        for thermostat in data.daikin.get_thermostats().values()
        if DaikinThermostatCapability.EMERGENCY_HEAT in thermostat.capabilities
    ]
    async_add_entities(entities, True)


class DaikinOneEmergencyHeatSwitch(DaikinOneEntity[DaikinThermostat], SwitchEntity):
    def __init__(
        self,
        description: SwitchEntityDescription,
        data: DaikinOneData,
        thermostat: DaikinThermostat,
    ):
        super().__init__(data, thermostat)
        self.entity_description = description

        match data.entry.data[CONF_OPTION_ENTITY_UID_SCHEMA_VERSION_KEY]:
            case 0 | 1:
                self._attr_unique_id = f"{self._device.id}-{description.key}"
            case _:
                raise ValueError("unexpected entity uid schema version")

        self.update_entity_attributes()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_mode(DaikinThermostatMode.AUX_HEAT)

    async def async_turn_off(self, **kwargs: Any) -> None:
        # An already-off switch must not change cooling, auto, or off to heating.
        if self._device.mode == DaikinThermostatMode.AUX_HEAT:
            await self._set_mode(DaikinThermostatMode.HEAT)

    async def _set_mode(self, mode: DaikinThermostatMode) -> None:
        def update(t: DaikinThermostat) -> None:
            t.mode = mode

        await self.update_state_optimistically(
            operation=lambda: self._data.daikin.set_thermostat_mode(self._device.id, mode),
            optimistic_update=update,
            check=lambda t: t.mode == mode,
        )

    async def async_get_device(self) -> DaikinThermostat:
        return self._data.daikin.get_thermostat(self._device.id)

    def update_entity_attributes(self) -> None:
        self._attr_available = self._device.online
        self._attr_is_on = self._device.mode == DaikinThermostatMode.AUX_HEAT

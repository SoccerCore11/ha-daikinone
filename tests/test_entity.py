from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.climate import ClimateEntityDescription
from homeassistant.components.climate.const import PRESET_AWAY, PRESET_NONE, ClimateEntityFeature, HVACMode
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.switch import SwitchEntityDescription

from custom_components.daikinone import DaikinOneData
from custom_components.daikinone.client.client import DaikinOne
from custom_components.daikinone.client.mapping import map_thermostat
from custom_components.daikinone.client.models import DaikinIndoorUnit, DaikinThermostatMode, DaikinUserCredentials
from custom_components.daikinone.client.wire import DAIKIN_API_URL_DEVICE_DATA, DaikinDeviceDataResponse
from custom_components.daikinone.climate import DaikinOneThermostat
from custom_components.daikinone.const import CONF_OPTION_ENTITY_UID_SCHEMA_VERSION_KEY
from custom_components.daikinone.sensor import DaikinOneEquipmentSensor, DaikinOneThermostatSensor
from custom_components.daikinone.switch import DaikinOneEmergencyHeatSwitch
from custom_components.daikinone.switch import async_setup_entry as setup_switches
from tests.test_mapping import AIR_HANDLER_DATA, _make_device


@pytest.fixture
def daikin_client() -> DaikinOne:
    creds = DaikinUserCredentials(email="test@example.com", password="password")
    client = DaikinOne(creds)
    client._DaikinOne__thermostats.clear()  # type: ignore[attr-defined]
    return client


@pytest.fixture
def data(daikin_client: DaikinOne) -> DaikinOneData:
    entry = SimpleNamespace(data={CONF_OPTION_ENTITY_UID_SCHEMA_VERSION_KEY: 1})
    return DaikinOneData(_hass=None, entry=entry, daikin=daikin_client)  # type: ignore[arg-type]


def _power_description() -> SensorEntityDescription:
    return SensorEntityDescription(key="power", name="Power", has_entity_name=True)


def _humidity_description() -> SensorEntityDescription:
    return SensorEntityDescription(key="humidity", name="Humidity", has_entity_name=True)


async def _refresh(daikin_client: DaikinOne, mock_req: AsyncMock, payload: dict[str, Any]) -> None:
    mock_req.return_value = [payload]
    await daikin_client.update()


class TestEntityAvailability:
    async def test_equipment_sensor_unavailable_when_equipment_skipped(
        self, daikin_client: DaikinOne, data: DaikinOneData
    ) -> None:
        with patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as mock_req:
            await _refresh(daikin_client, mock_req, _make_device(AIR_HANDLER_DATA))

            thermostat = daikin_client.get_thermostats()["device123"]
            unit = next(e for e in thermostat.equipment.values() if isinstance(e, DaikinIndoorUnit))
            sensor = DaikinOneEquipmentSensor(
                description=_power_description(), data=data, device=unit, attribute=lambda e: e.power_usage
            )

            bad_ah = {**AIR_HANDLER_DATA, "ctAHSerialNoCharacter1_15": "he\ufffdlo"}
            await _refresh(daikin_client, mock_req, _make_device(bad_ah))
            await sensor.async_update(no_throttle=True)

        assert sensor.available is False
        # last-known _device is retained so attributes can recover cleanly
        assert sensor._device.id == unit.id

    async def test_equipment_sensor_recovers_when_equipment_returns(
        self, daikin_client: DaikinOne, data: DaikinOneData
    ) -> None:
        with patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as mock_req:
            await _refresh(daikin_client, mock_req, _make_device(AIR_HANDLER_DATA))

            thermostat = daikin_client.get_thermostats()["device123"]
            unit = next(e for e in thermostat.equipment.values() if isinstance(e, DaikinIndoorUnit))
            sensor = DaikinOneEquipmentSensor(
                description=_power_description(), data=data, device=unit, attribute=lambda e: e.power_usage
            )

            bad_ah = {**AIR_HANDLER_DATA, "ctAHSerialNoCharacter1_15": "he\ufffdlo"}
            await _refresh(daikin_client, mock_req, _make_device(bad_ah))
            await sensor.async_update(no_throttle=True)
            assert sensor.available is False

            recovered = {**AIR_HANDLER_DATA, "ctIndoorPower": 1230}
            await _refresh(daikin_client, mock_req, _make_device(recovered))
            await sensor.async_update(no_throttle=True)

        assert sensor.available is True
        assert sensor._device.power_usage == 123.0

    async def test_thermostat_sensor_unaffected_by_equipment_availability(
        self, daikin_client: DaikinOne, data: DaikinOneData
    ) -> None:
        with patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as mock_req:
            await _refresh(daikin_client, mock_req, _make_device(AIR_HANDLER_DATA))

            thermostat = daikin_client.get_thermostats()["device123"]
            sensor = DaikinOneThermostatSensor(
                description=_humidity_description(),
                data=data,
                device=thermostat,
                attribute=lambda t: t.indoor_humidity,
            )

            await sensor.async_update(no_throttle=True)

        assert sensor.available is True
        assert sensor.native_value == 45


def _climate(data: DaikinOneData, **fields: Any) -> DaikinOneThermostat:
    thermostat = map_thermostat(DaikinDeviceDataResponse(**_make_device(fields)))
    return DaikinOneThermostat(ClimateEntityDescription(key=thermostat.id), data, thermostat)


def _switch(data: DaikinOneData, **fields: Any) -> DaikinOneEmergencyHeatSwitch:
    thermostat = map_thermostat(DaikinDeviceDataResponse(**_make_device(fields)))
    return DaikinOneEmergencyHeatSwitch(
        SwitchEntityDescription(key="emergency_heat", translation_key="emergency_heat", has_entity_name=True),
        data,
        thermostat,
    )


class TestAwayPreset:
    @pytest.mark.parametrize("away", [True, False, None])
    def test_native_state_independent_of_emergency_heat(self, data: DaikinOneData, away: bool | None) -> None:
        fields = {"mode": 4}
        if away is not None:
            fields["geofencingAway"] = away
        climate = _climate(data, **fields)
        climate.update_entity_attributes()
        assert climate.hvac_mode == HVACMode.HEAT
        assert climate.preset_mode == (None if away is None else PRESET_AWAY if away else PRESET_NONE)
        assert bool(climate.supported_features & ClimateEntityFeature.PRESET_MODE) is (away is not None)
        assert "emergency_heat" not in climate.preset_modes

    @pytest.mark.parametrize("away", [True, False])
    async def test_preset_write_preserves_emergency_heat_and_schedule(
        self, daikin_client: DaikinOne, data: DaikinOneData, away: bool
    ) -> None:
        climate = _climate(data, geofencingAway=not away, mode=4)
        remote = _make_device({"geofencingAway": away, "mode": 4})
        with (
            patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as request,
            patch.object(climate, "async_write_ha_state"),
        ):
            request.side_effect = [None, [remote], [remote]]
            await climate.async_set_preset_mode(PRESET_AWAY if away else PRESET_NONE)
        assert request.await_args_list[0].kwargs == {
            "url": f"{DAIKIN_API_URL_DEVICE_DATA}/device123",
            "method": "PUT",
            "body": {"geofencingAway": away},
        }
        assert climate.preset_mode == (PRESET_AWAY if away else PRESET_NONE)
        assert climate._device.mode == DaikinThermostatMode.AUX_HEAT
        assert climate._device.schedule.enabled is True

    @pytest.mark.parametrize("preset", ["emergency_heat", "invalid"])
    async def test_rejects_invalid_preset(self, data: DaikinOneData, preset: str) -> None:
        climate = _climate(data, geofencingAway=False)
        with pytest.raises(ValueError, match="unsupported preset"):
            await climate.async_set_preset_mode(preset)

    async def test_rejects_away_when_not_reported(self, data: DaikinOneData) -> None:
        with pytest.raises(ValueError, match="unsupported preset"):
            await _climate(data).async_set_preset_mode(PRESET_AWAY)

    @pytest.mark.parametrize("failure_during_refresh", [False, True])
    async def test_api_failure_does_not_freeze_updates(
        self, daikin_client: DaikinOne, data: DaikinOneData, failure_during_refresh: bool
    ) -> None:
        climate = _climate(data, geofencingAway=False)
        with (
            patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as request,
            patch.object(climate, "async_write_ha_state"),
        ):
            failure = RuntimeError("API unavailable")
            request.side_effect = [None, failure] if failure_during_refresh else failure
            with pytest.raises(RuntimeError, match="API unavailable"):
                await climate.async_set_preset_mode(PRESET_AWAY)
        assert climate._updates_paused is False
        if not failure_during_refresh:
            assert climate._device.away_mode is False


class TestEmergencyHeatSwitch:
    @pytest.mark.parametrize("mode", [0, 1, 2, 3])
    async def test_turning_off_inactive_switch_preserves_hvac_mode(self, data: DaikinOneData, mode: int) -> None:
        switch = _switch(data, mode=mode, geofencingAway=True)
        with patch.object(data.daikin, "set_thermostat_mode", new_callable=AsyncMock) as setter:
            await switch.async_turn_off()
        setter.assert_not_awaited()
        assert switch._device.mode.value == mode

    @pytest.mark.parametrize(("initial", "target"), [(1, 4), (4, 1)])
    async def test_switch_write_preserves_away(
        self, daikin_client: DaikinOne, data: DaikinOneData, initial: int, target: int
    ) -> None:
        switch = _switch(data, mode=initial, geofencingAway=True)
        remote = _make_device({"mode": target, "geofencingAway": True})
        with (
            patch.object(daikin_client._transport, "request", new_callable=AsyncMock) as request,
            patch.object(switch, "async_write_ha_state"),
        ):
            request.side_effect = [None, [remote], [remote]]
            await (switch.async_turn_on() if target == 4 else switch.async_turn_off())
        assert request.await_args_list[0].kwargs["body"] == {"mode": target}
        assert switch.is_on is (target == 4)
        assert switch._device.away_mode is True

    def test_offline_switch_unavailable(self, data: DaikinOneData) -> None:
        switch = _switch(data, mode=4)
        switch._device.online = False
        switch.update_entity_attributes()
        assert switch.available is False

    @pytest.mark.parametrize("available", [True, False])
    async def test_setup_only_adds_supported_switches(
        self, daikin_client: DaikinOne, data: DaikinOneData, available: bool
    ) -> None:
        payload = _make_device({"ctSystemCapEmergencyHeat": True, "modeEmHeatAvailable": available})
        with patch.object(daikin_client._transport, "request", new_callable=AsyncMock, return_value=[payload]):
            await daikin_client.update()
        add_entities = Mock()
        await setup_switches(SimpleNamespace(data={"daikinone": data}), data.entry, add_entities)
        assert len(add_entities.call_args.args[0]) == int(available)

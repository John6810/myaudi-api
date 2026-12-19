"""Tests for audi_connect.models module."""

import pytest
from datetime import datetime, timezone

from audi_connect.models import VehicleDataResponse, Field, TripDataResponse, LockState, DoorState, WindowState


class TestField:
    def test_basic_field(self):
        f = Field({"textId": "TOTAL_RANGE", "value": 450, "unit": "km"})
        assert f.name == "TOTAL_RANGE"
        assert f.value == 450
        assert f.unit == "km"

    def test_str_with_unit(self):
        f = Field({"textId": "RANGE", "value": 100, "unit": "km"})
        assert str(f) == "RANGE: 100km"

    def test_str_without_unit(self):
        f = Field({"textId": "STATUS", "value": "ok"})
        assert str(f) == "STATUS: ok"

    def test_missing_fields(self):
        f = Field({})
        assert f.name is None
        assert f.value is None
        assert f.unit is None
        assert f.id is None

    def test_measure_time_from_tss(self):
        f = Field({"textId": "X", "tsTssReceivedUtc": "2024-01-01"})
        assert f.measure_time == "2024-01-01"

    def test_measure_time_fallback_to_car_captured(self):
        f = Field({"textId": "X", "tsCarCaptured": "2024-02-02"})
        assert f.measure_time == "2024-02-02"


class TestVehicleDataResponse:
    @pytest.mark.asyncio
    async def test_range_without_access_never_confirms_lock(self):
        from unittest.mock import AsyncMock
        from audi_connect.vehicle import AudiVehicle

        auth = AsyncMock()
        auth.get_stored_vehicle_data.return_value = {
            "access": {"accessStatus": {"value": {"doors": None}}},
            "fuelStatus": {"rangeStatus": {"value": {
                "carCapturedTimestamp": "now", "totalRange_km": 50,
            }}},
        }
        car = AudiVehicle(auth, {"vin": "car"})
        await car._fetch_vehicle_data()
        assert car.get_brief()["range"] == "50 km"
        assert car.get_brief()["locked"] == "Locked"  # compatibility only
        assert car.get_dashboard()["access"]["state"] == "unknown"
        assert car.action_observation("lock") == (None, None)

    @pytest.mark.parametrize("broken", [None, 42, [], "bad"])
    def test_partial_sections_preserve_zero_range(self, broken):
        response = VehicleDataResponse({
            "fuelStatus": {"rangeStatus": {"value": {
                "carCapturedTimestamp": "now", "totalRange_km": 0, "primaryEngine": broken,
            }}},
            "charging": broken, "access": broken, "climatisation": broken,
        })
        assert response.get_field("TOTAL_RANGE").value == 0
        assert response.get_state("stateOfCharge") is None
        assert response.thermal_states == {}

    @pytest.mark.parametrize("bad", [None, "locked", ["locked", {}], {}, [None]])
    def test_partial_access_preserves_other_doors_and_windows(self, bad):
        entries = [None, {"name": []}, {"name": "frontLeft", "status": bad},
                   {"name": "rearRight", "status": ["closed", "locked"]}]
        response = VehicleDataResponse({"access": {"accessStatus": {"value": {
            "doors": entries, "windows": entries,
        }}}})
        assert response.get_field("LOCK_STATE_RIGHT_REAR_DOOR").value == LockState.LOCKED
        assert response.get_field("STATE_RIGHT_REAR_WINDOW").value == WindowState.CLOSED
        assert response.get_field("LOCK_STATE_LEFT_FRONT_DOOR") is None
        assert response.get_field("STATE_LEFT_FRONT_WINDOW") is None

    @pytest.mark.parametrize("broken", [None, {}, "bad", 42])
    def test_invalid_access_collections(self, broken):
        response = VehicleDataResponse({"access": {"accessStatus": {"value": {
            "doors": broken, "windows": broken,
        }}}})
        assert not response.data_fields

    def test_invalid_duplicate_does_not_hide_ambiguity(self):
        response = VehicleDataResponse({"access": {"accessStatus": {"value": {"doors": [
            {"name": "frontLeft", "status": None},
            {"name": "frontLeft", "status": ["locked", "closed"]},
        ]}}}})
        assert response.duplicate_doors

    def _make_data(self, **overrides):
        """Build a minimal vehicle data dict."""
        base = {}
        base.update(overrides)
        return base

    def test_empty_data(self):
        vdr = VehicleDataResponse({})
        assert vdr.data_fields == []
        assert vdr.states == []

    def test_parses_total_range(self):
        data = {
            "fuelStatus": {
                "rangeStatus": {
                    "value": {
                        "totalRange_km": 500,
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                    }
                }
            }
        }
        vdr = VehicleDataResponse(data)
        range_fields = [f for f in vdr.data_fields if f.name == "TOTAL_RANGE"]
        assert len(range_fields) == 1
        assert range_fields[0].value == 500

    def test_parses_odometer(self):
        data = {
            "measurements": {
                "odometerStatus": {
                    "value": {
                        "odometer": 55000,
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                    }
                }
            }
        }
        vdr = VehicleDataResponse(data)
        odo_fields = [f for f in vdr.data_fields if f.name == "UTC_TIME_AND_KILOMETER_STATUS"]
        assert len(odo_fields) == 1
        assert odo_fields[0].value == 55000

    def test_parses_charging_state(self):
        data = {
            "charging": {
                "batteryStatus": {
                    "value": {
                        "currentSOC_pct": 80,
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                    }
                },
                "chargingStatus": {
                    "value": {
                        "chargingState": "charging",
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                    }
                },
            }
        }
        vdr = VehicleDataResponse(data)
        soc_states = [s for s in vdr.states if s["name"] == "stateOfCharge"]
        assert len(soc_states) == 1
        assert soc_states[0]["value"] == 80

    def test_parses_door_states(self):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [
                            {"name": "frontLeft", "status": ["locked", "closed"]},
                            {"name": "frontRight", "status": ["locked", "closed"]},
                        ],
                        "windows": [],
                    }
                }
            }
        }
        vdr = VehicleDataResponse(data)
        lock_fields = [f for f in vdr.data_fields if "LOCK_STATE" in (f.name or "")]
        assert len(lock_fields) == 2
        # locked = "2"
        assert all(f.value == "2" for f in lock_fields)

    def test_parses_window_states(self):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [],
                        "windows": [
                            {"name": "frontLeft", "status": ["closed"]},
                            {"name": "frontRight", "status": ["open"]},
                        ],
                    }
                }
            }
        }
        vdr = VehicleDataResponse(data)
        window_fields = [f for f in vdr.data_fields if "WINDOW" in (f.name or "")]
        assert len(window_fields) == 2
        closed_windows = [f for f in window_fields if f.value == "3"]
        open_windows = [f for f in window_fields if f.value == "0"]
        assert len(closed_windows) == 1
        assert len(open_windows) == 1

    def test_window_state_searches_full_status_list(self):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [],
                        "windows": [
                            {"name": "frontLeft", "status": ["unknown", "open"]},
                            {"name": "frontRight", "status": ["unknown", "closed"]},
                            {"name": "rearLeft", "status": ["open", "unsupported"]},
                        ],
                    }
                }
            }
        }

        vdr = VehicleDataResponse(data)
        assert vdr.get_field("STATE_LEFT_FRONT_WINDOW").value == WindowState.OPEN.value
        assert vdr.get_field("STATE_RIGHT_FRONT_WINDOW").value == WindowState.CLOSED.value
        assert vdr.get_field("STATE_LEFT_REAR_WINDOW") is None

    def test_window_state_remains_unknown_without_explicit_state(self):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [],
                        "windows": [
                            {"name": "frontLeft", "status": ["unknown"]},
                            {"name": "frontRight", "status": []},
                        ],
                    }
                }
            }
        }

        vdr = VehicleDataResponse(data)
        assert vdr.get_field("STATE_LEFT_FRONT_WINDOW").value == WindowState.UNKNOWN.value
        # Empty status lists were historically omitted and remain so for
        # compatibility; absence is exposed as None by the structured API.
        assert vdr.get_field("STATE_RIGHT_FRONT_WINDOW") is None

    @pytest.mark.parametrize("status", [["open", "closed"], ["closed", "open"]])
    def test_contradictory_window_state_is_unknown_regardless_of_order(self, status):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [],
                        "windows": [{"name": "frontLeft", "status": status}],
                    }
                }
            }
        }

        field = VehicleDataResponse(data).get_field("STATE_LEFT_FRONT_WINDOW")
        assert field.value == WindowState.UNKNOWN.value

    @pytest.mark.parametrize(
        ("status", "field_name", "expected"),
        [
            (["locked", "unlocked", "closed"], "LOCK_STATE_LEFT_FRONT_DOOR", LockState.UNKNOWN.value),
            (["unlocked", "locked", "closed"], "LOCK_STATE_LEFT_FRONT_DOOR", LockState.UNKNOWN.value),
            (["locked", "open", "closed"], "OPEN_STATE_LEFT_FRONT_DOOR", DoorState.UNKNOWN.value),
            (["locked", "closed", "open"], "OPEN_STATE_LEFT_FRONT_DOOR", DoorState.UNKNOWN.value),
        ],
    )
    def test_contradictory_door_state_is_unknown_regardless_of_order(self, status, field_name, expected):
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [{"name": "frontLeft", "status": status}],
                        "windows": [],
                    }
                }
            }
        }

        assert VehicleDataResponse(data).get_field(field_name).value == expected


class TestTripDataResponse:
    def test_full_data(self):
        data = {
            "tripID": "123",
            "averageElectricEngineConsumption": 150,
            "averageFuelConsumption": 65,
            "averageSpeed": 80,
            "mileage": 250,
            "startMileage": 100,
            "traveltime": 180,
            "timestamp": "2024-01-01",
            "overallMileage": 50000,
            "zeroEmissionDistance": 50,
        }
        trip = TripDataResponse(data)
        assert trip.trip_id == "123"
        assert trip.average_electric_consumption == 15.0
        assert trip.average_fuel_consumption == 6.5
        assert trip.average_speed == 80
        assert trip.mileage == 250
        assert trip.start_mileage == 100
        assert trip.travel_time == 180
        assert trip.overall_mileage == 50000
        assert trip.zero_emission_distance == 50

    def test_missing_optional_fields(self):
        trip = TripDataResponse({})
        assert trip.trip_id is None
        assert trip.average_electric_consumption is None
        assert trip.average_fuel_consumption is None
        assert trip.average_speed is None
        assert trip.mileage is None


class TestEnums:
    def test_lock_state_values(self):
        assert LockState.UNKNOWN.value == "0"
        assert LockState.LOCKED.value == "2"
        assert LockState.UNLOCKED.value == "3"
        assert LockState.CLOSED.value == "3"
        assert LockState.CLOSED is LockState.UNLOCKED
        assert LockState("3").name == "CLOSED"

    def test_door_state_values(self):
        assert DoorState.UNKNOWN.value == "0"
        assert DoorState.CLOSED.value == "3"

    def test_window_state_values(self):
        assert WindowState.OPEN.value == "0"
        assert WindowState.CLOSED.value == "3"

    def test_enum_string_comparison(self):
        """Enums are str subclasses, so they can be compared to plain strings."""
        assert LockState.LOCKED == "2"
        assert WindowState.CLOSED == "3"

    def test_door_states_used_in_parsing(self):
        """Verify that parsed door data uses enum-compatible values."""
        data = {
            "access": {
                "accessStatus": {
                    "value": {
                        "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                        "doors": [
                            {"name": "frontLeft", "status": ["locked", "closed"]},
                        ],
                        "windows": [],
                    }
                }
            }
        }
        vdr = VehicleDataResponse(data)
        lock_fields = [f for f in vdr.data_fields if f.name == "LOCK_STATE_LEFT_FRONT_DOOR"]
        assert len(lock_fields) == 1
        assert lock_fields[0].value == LockState.LOCKED.value


class TestVehicleDataResponseIndexes:
    def test_get_field_returns_indexed_entry(self):
        data = {
            "fuelStatus": {"rangeStatus": {"value": {
                "totalRange_km": 500,
                "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
            }}}
        }
        vdr = VehicleDataResponse(data)
        field = vdr.get_field("TOTAL_RANGE")
        assert field is not None
        assert field.value == 500

    def test_get_field_returns_none_for_missing(self):
        vdr = VehicleDataResponse({})
        assert vdr.get_field("TOTAL_RANGE") is None

    def test_get_state_returns_indexed_entry(self):
        data = {
            "charging": {
                "batteryStatus": {"value": {
                    "currentSOC_pct": 80,
                    "carCapturedTimestamp": "2024-01-01T00:00:00+0000",
                }},
            }
        }
        vdr = VehicleDataResponse(data)
        state = vdr.get_state("stateOfCharge")
        assert state is not None
        assert state["value"] == 80

    def test_get_state_returns_none_for_missing(self):
        vdr = VehicleDataResponse({})
        assert vdr.get_state("stateOfCharge") is None

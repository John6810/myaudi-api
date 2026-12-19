"""Partial trip telemetry must not discard other measurements or valid trips."""

from unittest.mock import AsyncMock

import pytest

from audi_connect.models import TripDataResponse
from audi_connect.vehicle import AudiVehicle


@pytest.mark.parametrize("invalid", [None, "unknown", {}, float("inf"), "NaN", False])
def test_invalid_trip_measurements_are_unknown(invalid):
    trip = TripDataResponse({
        "tripID": "partial",
        "averageElectricEngineConsumption": invalid,
        "averageFuelConsumption": invalid,
        "averageSpeed": invalid,
        "mileage": invalid,
        "startMileage": invalid,
        "traveltime": invalid,
        "overallMileage": invalid,
        "zeroEmissionDistance": invalid,
    })
    assert trip.trip_id == "partial"
    assert trip.average_electric_consumption is None
    assert trip.average_fuel_consumption is None
    assert trip.average_speed is None
    assert trip.mileage is None
    assert trip.start_mileage is None
    assert trip.travel_time is None
    assert trip.overall_mileage is None
    assert trip.zero_emission_distance is None


def test_partial_trip_keeps_numeric_strings_and_zeroes():
    trip = TripDataResponse({
        "averageFuelConsumption": None,
        "averageElectricEngineConsumption": "125",
        "averageSpeed": "0",
        "zeroEmissionDistance": 0,
        "mileage": "invalid",
    })
    assert trip.average_fuel_consumption is None
    assert trip.average_electric_consumption == 12.5
    assert trip.average_speed == 0
    assert trip.zero_emission_distance == 0
    assert trip.mileage is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, attribute", [
    ("shortTerm", "trip_shortterm"),
    ("longTerm", "trip_longterm"),
])
async def test_mixed_trip_list_preserves_highest_numeric_mileage(kind, attribute):
    auth = AsyncMock()
    auth.get_tripdata.return_value = {"tripDataList": {"tripData": [
        None,
        {"tripID": "missing"},
        {"tripID": "unknown", "overallMileage": None},
        {"tripID": "older", "overallMileage": "900"},
        {"tripID": "latest", "overallMileage": "1000", "averageSpeed": None, "mileage": 42},
        {"tripID": "invalid", "overallMileage": "bad"},
    ]}}
    vehicle = AudiVehicle(auth, {"vin": "TEST"})
    await vehicle._fetch_trip(kind)
    trip = getattr(vehicle, attribute)
    assert trip is not None
    assert trip.trip_id == "latest"
    assert trip.overall_mileage == 1000
    assert trip.average_speed is None
    assert trip.mileage == 42
    auth.get_tripdata.assert_awaited_once_with(vehicle.vin, kind)

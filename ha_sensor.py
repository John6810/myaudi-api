#!/usr/bin/env python3
"""
Home Assistant command_line sensor script.
Outputs vehicle data as JSON to stdout.
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

from audi_connect.connection import connect_and_get_vehicles, create_session
from audi_connect.exceptions import AudiConnectError, VehicleNotFoundError


async def get_vehicle_data() -> dict:
    async with create_session() as session:
        _, vehicles = await connect_and_get_vehicles(
            session,
            username=os.getenv("AUDI_USERNAME"),
            password=os.getenv("AUDI_PASSWORD"),
            country=os.getenv("AUDI_COUNTRY", "DE"),
            spin=os.getenv("AUDI_SPIN"),
            api_level=int(os.getenv("AUDI_API_LEVEL", "1")),
            quiet=True,
            auth0_only=os.getenv("AUDI_AUTH0_ONLY") == "1",
        )

        target = os.getenv("AUDI_DEFAULT_VIN", "").strip().upper()
        if target:
            vehicles = [car for car in vehicles if car.vin.upper() == target]
            if len(vehicles) != 1:
                raise VehicleNotFoundError("Expected one configured vehicle")
        if not vehicles:
            return {}

        vehicle = vehicles[0]
        await vehicle.update(trips=False)
        if not vehicle.status_available:
            raise AudiConnectError("Vehicle status unavailable")

        pos = vehicle.position
        locked, closed = vehicle.sensor_access
        warnings = vehicle.warning_lights
        return {
            "vin": vehicle.vin,
            "model": vehicle.model,
            "mileage": vehicle.mileage,
            "range": vehicle.range_km,
            "battery_soc": vehicle.state_of_charge,
            "charging_state": vehicle.charging_state,
            "plug_state": vehicle.plug_state,
            "latitude": pos.get("latitude") if pos else None,
            "longitude": pos.get("longitude") if pos else None,
            "doors_locked": locked,
            "windows_closed": closed,
            "climatisation": vehicle.climatisation_state,
            "warning_lights_available": warnings["available"],
            "warning_lights_count": warnings["count"],
            "warning_lights_items": warnings["items"],
            "warning_lights_captured_at": warnings["captured_at"],
        }


def main():
    try:
        data = asyncio.run(get_vehicle_data())
        print(json.dumps(data))
    except Exception:  # noqa: BLE001 - never include upstream details in sensor output
        print(json.dumps({"error": "Vehicle data unavailable"}))
        sys.exit(1)


if __name__ == "__main__":
    main()

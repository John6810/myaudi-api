"""Data models for parsing Audi Connect API responses."""

import logging
from enum import Enum
from typing import Any, ClassVar, Optional

from .utils import get_attr

_LOGGER = logging.getLogger(__name__)


class LockState(str, Enum):
    """Door lock states from the Audi API.

    ``CLOSED`` remains the canonical member for value ``"3"`` for compatibility.
    New code should use the semantically accurate ``UNLOCKED`` alias.
    """
    UNKNOWN = "0"
    LOCKED = "2"
    CLOSED = "3"
    UNLOCKED = CLOSED


class DoorState(str, Enum):
    """Door open/close states from the Audi API."""
    UNKNOWN = "0"
    OPEN = "2"
    CLOSED = "3"


class WindowState(str, Enum):
    """Window open/close states from the Audi API."""
    UNKNOWN = "unknown"
    OPEN = "0"
    CLOSED = "3"


class VehicleDataResponse:
    OLDAPI_MAPPING: ClassVar[dict[str, str]] = {
        "frontRightLock": "LOCK_STATE_RIGHT_FRONT_DOOR",
        "frontRightOpen": "OPEN_STATE_RIGHT_FRONT_DOOR",
        "frontLeftLock": "LOCK_STATE_LEFT_FRONT_DOOR",
        "frontLeftOpen": "OPEN_STATE_LEFT_FRONT_DOOR",
        "rearRightLock": "LOCK_STATE_RIGHT_REAR_DOOR",
        "rearRightOpen": "OPEN_STATE_RIGHT_REAR_DOOR",
        "rearLeftLock": "LOCK_STATE_LEFT_REAR_DOOR",
        "rearLeftOpen": "OPEN_STATE_LEFT_REAR_DOOR",
        "trunkLock": "LOCK_STATE_TRUNK_LID",
        "trunkOpen": "OPEN_STATE_TRUNK_LID",
        "bonnetLock": "LOCK_STATE_HOOD",
        "bonnetOpen": "OPEN_STATE_HOOD",
        "sunRoofWindow": "STATE_SUN_ROOF_MOTOR_COVER",
        "frontLeftWindow": "STATE_LEFT_FRONT_WINDOW",
        "frontRightWindow": "STATE_RIGHT_FRONT_WINDOW",
        "rearLeftWindow": "STATE_LEFT_REAR_WINDOW",
        "rearRightWindow": "STATE_RIGHT_REAR_WINDOW",
        "roofCoverWindow": "STATE_ROOF_COVER_WINDOW",
    }

    def __init__(self, data: dict):
        self.data_fields: list[Field] = []
        self.states: list[dict] = []
        self._fields_by_name: dict[str, Field] = {}
        self._legacy_access_fields_by_name: dict[str, Field] = {}
        self._states_by_name: dict[str, dict] = {}

        # Range and fuel
        self._try_append_field(data, "TOTAL_RANGE", ["fuelStatus", "rangeStatus", "value", "totalRange_km"])
        self._try_append_field(data, "TANK_LEVEL_IN_PERCENTAGE", ["measurements", "fuelLevelStatus", "value", "currentFuelLevel_pct"])
        self._try_append_field(data, "UTC_TIME_AND_KILOMETER_STATUS", ["measurements", "odometerStatus", "value", "odometer"])

        # Maintenance
        self._try_append_field(data, "MAINTENANCE_INTERVAL_TIME_TO_INSPECTION", ["vehicleHealthInspection", "maintenanceStatus", "value", "inspectionDue_days"])
        self._try_append_field(data, "MAINTENANCE_INTERVAL_DISTANCE_TO_INSPECTION", ["vehicleHealthInspection", "maintenanceStatus", "value", "inspectionDue_km"])
        self._try_append_field(data, "MAINTENANCE_INTERVAL_TIME_TO_OIL_CHANGE", ["vehicleHealthInspection", "maintenanceStatus", "value", "oilServiceDue_days"])
        self._try_append_field(data, "MAINTENANCE_INTERVAL_DISTANCE_TO_OIL_CHANGE", ["vehicleHealthInspection", "maintenanceStatus", "value", "oilServiceDue_km"])
        self._try_append_field(data, "OIL_LEVEL_DIPSTICKS_PERCENTAGE", ["oilLevel", "oilLevelStatus", "value", "value"])
        self._try_append_field(data, "ADBLUE_RANGE", ["measurements", "rangeStatus", "value", "adBlueRange"])

        # Lights
        self._try_append_field(data, "LIGHT_STATUS", ["vehicleLights", "lightsStatus", "value", "lights"])

        # Windows and doors
        self._append_window_state(data)
        self._append_door_state(data)

        # Engine info
        self._try_append_state(data, "carType", -1, ["fuelStatus", "rangeStatus", "value", "carType"])
        self._try_append_state(data, "engineTypeFirstEngine", -2, ["fuelStatus", "rangeStatus", "value", "primaryEngine", "type"])
        self._try_append_state(data, "primaryEngineRange", -2, ["fuelStatus", "rangeStatus", "value", "primaryEngine", "remainingRange_km"])
        self._try_append_state(data, "primaryEngineRangePercent", -2, ["fuelStatus", "rangeStatus", "value", "primaryEngine", "currentSOC_pct"])
        self._try_append_state(data, "engineTypeSecondEngine", -2, ["fuelStatus", "rangeStatus", "value", "secondaryEngine", "type"])
        self._try_append_state(data, "secondaryEngineRange", -2, ["fuelStatus", "rangeStatus", "value", "secondaryEngine", "remainingRange_km"])
        self._try_append_state(data, "secondaryEngineRangePercent", -2, ["fuelStatus", "rangeStatus", "value", "secondaryEngine", "currentSOC_pct"])
        self._try_append_state(data, "hybridRange", -1, ["fuelStatus", "rangeStatus", "value", "totalRange_km"])

        # Charging
        self._try_append_state(data, "stateOfCharge", -1, ["charging", "batteryStatus", "value", "currentSOC_pct"])
        self._try_append_state(data, "chargingState", -1, ["charging", "chargingStatus", "value", "chargingState"])
        self._try_append_state(data, "chargeMode", -1, ["charging", "chargingStatus", "value", "chargeMode"])
        self._try_append_state(data, "chargingPower", -1, ["charging", "chargingStatus", "value", "chargePower_kW"])
        self._try_append_state(data, "actualChargeRate", -1, ["charging", "chargingStatus", "value", "chargeRate_kmph"])
        self._try_append_state(data, "chargeType", -1, ["charging", "chargingStatus", "value", "chargeType"])
        self._try_append_state(data, "targetstateOfCharge", -1, ["charging", "chargingSettings", "value", "targetSOC_pct"])
        self._try_append_state(data, "plugState", -1, ["charging", "plugStatus", "value", "plugConnectionState"])
        self._try_append_state(data, "remainingChargingTime", -1, ["charging", "chargingStatus", "value", "remainingChargingTimeToComplete_min"])
        self._try_append_state(data, "plugLockState", -1, ["charging", "plugStatus", "value", "plugLockState"])
        self._try_append_state(data, "externalPower", -1, ["charging", "plugStatus", "value", "externalPower"])
        self._try_append_state(data, "plugledColor", -1, ["charging", "plugStatus", "value", "ledColor"])

        # Climate
        # Preserve the legacy combined state, but keep the sources distinct for
        # confirmations: cabin cooling is not evidence of auxiliary heating.
        self.thermal_states = {}
        for domain, section in (("heater", "auxiliaryHeatingStatus"), ("climate", "climatisationStatus")):
            path = ["climatisation", section, "value", "climatisationState"]
            state = self._try_append_state(data, "climatisationState", -1, path)
            if state:
                self.thermal_states[domain] = state
        self._try_append_state(data, "remainingClimatisationTime", -1, ["climatisation", "climatisationStatus", "value", "remainingClimatisationTime_min"])

        self._append_warning_lights(data)

        # Build O(1) indexes from the lists. The lists remain authoritative
        # (some callers iterate them) — the dicts are a read-side cache.
        self._fields_by_name = {f.name: f for f in self.data_fields if f.name}
        self._states_by_name = {s["name"]: s for s in self.states}

    def _append_warning_lights(self, data: dict) -> None:
        """Keep 'no warnings' distinct from missing, errored or malformed data."""
        job = data.get("vehicleHealthWarnings")
        if not isinstance(job, dict) or job.get("error"):
            return
        report = job.get("warningLights")
        if not isinstance(report, dict) or report.get("error"):
            return
        value = report.get("value")
        if not isinstance(value, dict):
            return
        # Q4 reports an empty lamp list as capture time + mileage, without a
        # warningLights key (public Q4 payloads in upstream discussion #338).
        if "warningLights" not in value and value.keys() - {"carCapturedTimestamp", "mileage_km"}:
            return
        # Audi uses {} when a previously active lamp goes out. An explicit
        # null or a non-list is unreadable, not proof that the car is clear.
        lamps = value.get("warningLights", [])
        if not isinstance(lamps, list) or any(not isinstance(lamp, dict) for lamp in lamps):
            return

        def has_error(node):
            if isinstance(node, dict):
                return bool(node.get("error")) or any(has_error(v) for v in node.values())
            if isinstance(node, list):
                return any(has_error(v) for v in node)
            return False

        if not self.data_fields and not self.states and has_error(data):
            return
        # Only small, useful fields reach the API/HA recorder, never the base64
        # SVG icon or unrelated provider metadata. Preserve an unnamed lamp as
        # an item instead of silently understating the count.
        warnings = [
            {key: val for key in ("text", "category", "priority")
             if isinstance(val := lamp.get(key), (str, int)) and not isinstance(val, bool)}
            for lamp in lamps
        ]
        timestamp = value.get("carCapturedTimestamp")
        self.states.append({
            "name": "warningLights", "value": warnings,
            "measure_time": timestamp if isinstance(timestamp, str) else None,
        })

    def get_field(self, name: str) -> Optional["Field"]:
        return self._fields_by_name.get(name)

    def get_state(self, name: str) -> dict | None:
        return self._states_by_name.get(name)

    def get_legacy_access_field(self, name: str) -> Optional["Field"]:
        """Return the compatibility view used by pre-structured access helpers."""
        return self._legacy_access_fields_by_name.get(name)

    def _get_from_json(self, json_data: dict, loc: list[str]) -> Any:
        child = json_data
        for key in loc:
            if not isinstance(child, dict) or key not in child:
                return None
            child = child[key]
        return child

    def _try_append_field(self, json_data: dict, text_id: str, loc: list[str]) -> None:
        val = self._get_from_json(json_data, loc)
        if val is not None:
            ts_loc = loc[:-1] + ["carCapturedTimestamp"]
            ts = self._get_from_json(json_data, ts_loc)
            if ts:
                self.data_fields.append(Field({
                    "textId": text_id,
                    "value": val,
                    "tsCarCaptured": ts,
                }))

    def _try_append_state(self, json_data: dict, name: str, ts_offset: int, loc: list[str]) -> dict | None:
        val = self._get_from_json(json_data, loc)
        if val is not None:
            ts_loc = loc[:ts_offset] + ["carCapturedTimestamp"]
            ts = self._get_from_json(json_data, ts_loc)
            if ts:
                state = {"name": name, "value": val, "measure_time": ts}
                self.states.append(state)
                return state
        return None

    def _append_door_state(self, data: dict) -> None:
        doors = get_attr(data, "access.accessStatus.value.doors", [])
        ts = get_attr(data, "access.accessStatus.value.carCapturedTimestamp")
        seen = set()
        self.duplicate_doors = False
        for door in doors if isinstance(doors, list) else ():
            if not isinstance(door, dict) or not isinstance(door.get("name"), str):
                continue
            status = door.get("status")
            name = door["name"]
            if name + "Lock" not in self.OLDAPI_MAPPING:
                continue
            if name in seen:
                self.duplicate_doors = True
            seen.add(name)
            if not isinstance(status, list) or not all(isinstance(s, str) for s in status):
                continue
            states = set(status)
            if "unsupported" not in states:
                lock_name = self.OLDAPI_MAPPING[name + "Lock"]
                open_name = self.OLDAPI_MAPPING[name + "Open"]

                # Preserve the exact pre-structured interpretation for legacy
                # combined fields while normalizing explicit values below.
                self._legacy_access_fields_by_name[lock_name] = Field({
                    "textId": lock_name,
                    "value": LockState.LOCKED.value if "locked" in states else LockState.UNKNOWN.value,
                    "tsCarCaptured": ts,
                })
                self._legacy_access_fields_by_name[open_name] = Field({
                    "textId": open_name,
                    "value": DoorState.CLOSED.value if "closed" in states else DoorState.UNKNOWN.value,
                    "tsCarCaptured": ts,
                })

                locked = "locked" in states
                unlocked = "unlocked" in states
                opened = "open" in states
                closed = "closed" in states

                lock = LockState.UNKNOWN.value
                if locked != unlocked:
                    lock = LockState.LOCKED.value if locked else LockState.UNLOCKED.value

                open_state = DoorState.UNKNOWN.value
                if opened != closed:
                    open_state = DoorState.OPEN.value if opened else DoorState.CLOSED.value

                self.data_fields.append(Field({"textId": lock_name, "value": lock, "tsCarCaptured": ts}))
                self.data_fields.append(Field({"textId": open_name, "value": open_state, "tsCarCaptured": ts}))

    def _append_window_state(self, data: dict) -> None:
        windows = get_attr(data, "access.accessStatus.value.windows", [])
        ts = get_attr(data, "access.accessStatus.value.carCapturedTimestamp")
        seen = set()
        self.duplicate_windows = False
        for window in windows if isinstance(windows, list) else ():
            if not isinstance(window, dict) or not isinstance(window.get("name"), str):
                continue
            name = window["name"]
            if name in ("frontLeft", "frontRight", "rearLeft", "rearRight"):
                if name in seen:
                    self.duplicate_windows = True
                seen.add(name)
            status = window.get("status")
            if not isinstance(status, list) or not all(isinstance(s, str) for s in status):
                continue
            if not status or name + "Window" not in self.OLDAPI_MAPPING:
                continue
            field_name = self.OLDAPI_MAPPING[name + "Window"]

            # The historical parser inspected only status[0]. Keep that view
            # solely for legacy combined fields; structured state scans all
            # statuses and handles contradictions independently below.
            if status[0] != "unsupported":
                self._legacy_access_fields_by_name[field_name] = Field({
                    "textId": field_name,
                    "value": WindowState.CLOSED.value if status[0] == "closed" else WindowState.OPEN.value,
                    "tsCarCaptured": ts,
                })

            states = set(status)
            if "unsupported" not in states:
                opened = "open" in states
                closed = "closed" in states
                value = WindowState.UNKNOWN.value
                if opened != closed:
                    value = WindowState.OPEN.value if opened else WindowState.CLOSED.value
                self.data_fields.append(Field({
                    "textId": field_name,
                    "value": value,
                    "tsCarCaptured": ts,
                }))


class Field:
    def __init__(self, data: dict):
        self.name: str | None = data.get("textId")
        self.id: str | None = data.get("id")
        self.unit: str | None = data.get("unit")
        self.value: Any = data.get("value")
        self.measure_time: Any = data.get("tsTssReceivedUtc") or data.get("tsCarCaptured")
        self.send_time: Any = data.get("tsCarSentUtc")

    def __str__(self):
        s = f"{self.name}: {self.value}"
        if self.unit:
            s += self.unit
        return s


class TripDataResponse:
    @staticmethod
    def _integer(value: Any) -> int | None:
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value)
        except (ValueError, TypeError, OverflowError):
            return None

    @staticmethod
    def _consumption(value: Any) -> float | None:
        from math import isfinite

        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (ValueError, TypeError, OverflowError):
            return None
        return number / 10 if isfinite(number) else None

    @classmethod
    def latest(cls, entries: list) -> Optional["TripDataResponse"]:
        """Prefer the highest known odometer reading, keeping the first tie."""
        def rank(entry: dict) -> tuple[bool, int]:
            mileage = cls._integer(entry.get("overallMileage"))
            return mileage is not None, mileage or 0

        latest = max((item for item in entries if isinstance(item, dict)), key=rank, default=None)
        return cls(latest) if latest is not None else None

    def __init__(self, data: dict):
        self.trip_id: str | None = data.get("tripID")
        self.average_electric_consumption = self._consumption(
            data.get("averageElectricEngineConsumption")
        )
        self.average_fuel_consumption = self._consumption(data.get("averageFuelConsumption"))
        self.average_speed = self._integer(data.get("averageSpeed"))
        self.mileage = self._integer(data.get("mileage"))
        self.start_mileage = self._integer(data.get("startMileage"))
        self.travel_time = self._integer(data.get("traveltime"))
        self.timestamp: Any = data.get("timestamp")
        self.overall_mileage = self._integer(data.get("overallMileage"))
        self.zero_emission_distance = self._integer(data.get("zeroEmissionDistance"))

"""Vehicle representation with properties and remote actions."""

import asyncio
import logging
from datetime import datetime
from time import monotonic

from aiohttp import ClientResponseError
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from .auth import AudiAuth
from .exceptions import ActionFailedError, RequestTimeoutError
from .models import (
    DoorState,
    LockState,
    TripDataResponse,
    VehicleDataResponse,
    WindowState,
)
from .utils import get_attr, has_coordinates, parse_float, parse_int

_LOGGER = logging.getLogger(__name__)


def _retryable_action_error(error: BaseException) -> bool:
    if isinstance(error, ClientResponseError):
        return 500 <= error.status < 600
    return isinstance(error, (RequestTimeoutError, ConnectionError, OSError))


# Retry config for IDEMPOTENT vehicle actions only (lock, climate-stop,
# heater-stop). End state is the same whether applied once or N times.
# Non-idempotent actions (unlock, climate-start, heater-start) are NOT
# retried at this layer: a duplicated send can re-trigger notifications,
# extend the heater timer, or burn the ~6 req/h Audi budget on S-PIN tokens.
_idempotent_action_retry = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception(_retryable_action_error),
    reraise=True,
    before_sleep=lambda rs: _LOGGER.warning("Action failed, retrying (attempt %d)...", rs.attempt_number),
)

# Validation constants
MIN_CLIMATE_TEMP_C = 16.0
MAX_CLIMATE_TEMP_C = 30.0
MIN_HEATER_DURATION_MIN = 10
MAX_HEATER_DURATION_MIN = 60


class AudiVehicle:
    def __init__(self, auth: AudiAuth, vehicle_info: dict):
        self._auth = auth
        self.vin: str = vehicle_info.get("vin", "")
        self.csid: str = vehicle_info.get("csid", "")
        self.title: str = ""
        self.model: str = ""
        self.model_year: str = ""

        # Parse vehicle info
        self.title = vehicle_info.get("nickname") or get_attr(vehicle_info, "vehicle.media.shortName") or ""
        self.model = get_attr(vehicle_info, "vehicle.media.longName") or ""
        self.model_year = get_attr(vehicle_info, "vehicle.core.modelYear") or ""

        # Data storage
        self._vehicle_data: VehicleDataResponse | None = None
        self.status_available = False
        self._position: dict | None = None
        self._position_failed: bool = True  # No successful position request yet.
        self._trip_shortterm: TripDataResponse | None = None
        self._trip_longterm: TripDataResponse | None = None

        self.trip_read_failed = False
        self._trip_retry_at: dict[str, float] = {}

    async def update(self, *, status: bool = True, position: bool = True, trips: bool = True) -> None:
        """Fetch requested domains in parallel; default to the full dashboard."""
        _LOGGER.info("Updating vehicle data...")
        tasks = []
        if status:
            tasks.append(self._fetch_vehicle_data())
        if position:
            tasks.append(self._fetch_position())
        if trips:
            self.trip_read_failed = False
            tasks.extend(self._fetch_trip(kind) for kind in ("shortTerm", "longTerm")
                         if monotonic() >= self._trip_retry_at.get(kind, 0))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                _LOGGER.error("Fetch task %d failed: %s", i, type(result).__name__)

    async def _fetch_vehicle_data(self) -> None:
        self.status_available = False
        try:
            raw_data = await self._auth.get_stored_vehicle_data(self.vin)
            parsed = VehicleDataResponse(raw_data)
            if parsed.data_fields or parsed.states:
                self._vehicle_data = parsed
                self.status_available = True
        except Exception as e:
            _LOGGER.error("Failed to get vehicle data: %s", type(e).__name__)

    async def _fetch_position(self) -> None:
        try:
            self._position = await self._auth.get_stored_position(self.vin)
            self._position_failed = False
        except Exception as e:
            _LOGGER.debug("Failed to get position (may be moving): %s", type(e).__name__)
            self._position = None
            self._position_failed = True

    async def _fetch_trip(self, kind: str) -> None:
        if kind == "shortTerm":
            self._trip_shortterm = None
        else:
            self._trip_longterm = None
        try:
            trip_data = await self._auth.get_tripdata(self.vin, kind)
            container = trip_data.get("tripDataList") if isinstance(trip_data, dict) else None
            entries = container.get("tripData") if isinstance(container, dict) else None
            trip = TripDataResponse.latest(entries) if isinstance(entries, list) else None
            if trip is not None:
                if kind == "shortTerm":
                    self._trip_shortterm = trip
                else:
                    self._trip_longterm = trip
        except ClientResponseError as exc:
            if exc.status == 403:
                # The legacy service is not provisioned on some EVs.
                self._trip_retry_at[kind] = monotonic() + 24 * 3600
            else:
                self.trip_read_failed = True
            _LOGGER.debug("Trip request failed: HTTP %d", exc.status)
        except Exception as e:
            self.trip_read_failed = True
            _LOGGER.debug("Failed to get %s trip data: %s", kind, type(e).__name__)

    def _get_field(self, name: str) -> object | None:
        return self._vehicle_data.get_field(name) if self._vehicle_data else None

    def _get_state(self, name: str) -> dict | None:
        return self._vehicle_data.get_state(name) if self._vehicle_data else None

    def _get_legacy_access_field(self, name: str) -> object | None:
        return self._vehicle_data.get_legacy_access_field(name) if self._vehicle_data else None

    # --- Vehicle info ---

    @property
    def mileage(self) -> int | None:
        field = self._get_field("UTC_TIME_AND_KILOMETER_STATUS")
        return parse_int(field.value) if field else None

    @property
    def range_km(self) -> int | None:
        field = self._get_field("TOTAL_RANGE")
        return parse_int(field.value) if field else None

    @property
    def tank_level(self) -> int | None:
        field = self._get_field("TANK_LEVEL_IN_PERCENTAGE")
        return parse_int(field.value) if field else None

    @property
    def oil_level(self) -> int | None:
        field = self._get_field("OIL_LEVEL_DIPSTICKS_PERCENTAGE")
        return parse_int(field.value) if field else None

    @property
    def adblue_range(self) -> int | None:
        field = self._get_field("ADBLUE_RANGE")
        return parse_int(field.value) if field else None

    # --- Position ---

    @property
    def position(self) -> dict | None:
        if self._position and "data" in self._position:
            data = self._position["data"]
            return {
                "latitude": data.get("lat"),
                "longitude": data.get("lon"),
                "timestamp": data.get("carCapturedTimestamp"),
            }
        elif self._position:
            return {
                "latitude": self._position.get("lat"),
                "longitude": self._position.get("lon"),
                "timestamp": self._position.get("carCapturedTimestamp"),
            }
        return None

    @property
    def is_moving(self) -> bool:
        """True only when position is unavailable and the fetch didn't error out."""
        return self._position is None and not self._position_failed

    # --- Doors and locks ---

    def _lock_state(self, field_name: str) -> bool | None:
        """Return True/False only for an explicit locked/unlocked value."""
        field = self._get_field(field_name)
        if field is None:
            return None
        if field.value == LockState.LOCKED.value:
            return True
        if field.value == LockState.UNLOCKED.value:
            return False
        return None

    def _open_state(self, field_name: str) -> bool | None:
        """Return True/False only for an explicit open/closed value."""
        field = self._get_field(field_name)
        if field is None:
            return None
        if field.value == DoorState.OPEN.value:
            return True
        if field.value == DoorState.CLOSED.value:
            return False
        return None

    def _window_open_state(self, field_name: str) -> bool | None:
        """Return True/False only for an explicit open/closed window value."""
        field = self._get_field(field_name)
        if field is None:
            return None
        if field.value == WindowState.OPEN.value:
            return True
        if field.value == WindowState.CLOSED.value:
            return False
        return None

    @property
    def front_left_door_locked(self) -> bool | None:
        return self._lock_state("LOCK_STATE_LEFT_FRONT_DOOR")

    @property
    def front_right_door_locked(self) -> bool | None:
        return self._lock_state("LOCK_STATE_RIGHT_FRONT_DOOR")

    @property
    def rear_left_door_locked(self) -> bool | None:
        return self._lock_state("LOCK_STATE_LEFT_REAR_DOOR")

    @property
    def rear_right_door_locked(self) -> bool | None:
        return self._lock_state("LOCK_STATE_RIGHT_REAR_DOOR")

    @property
    def front_left_door_open(self) -> bool | None:
        return self._open_state("OPEN_STATE_LEFT_FRONT_DOOR")

    @property
    def front_right_door_open(self) -> bool | None:
        return self._open_state("OPEN_STATE_RIGHT_FRONT_DOOR")

    @property
    def rear_left_door_open(self) -> bool | None:
        return self._open_state("OPEN_STATE_LEFT_REAR_DOOR")

    @property
    def rear_right_door_open(self) -> bool | None:
        return self._open_state("OPEN_STATE_RIGHT_REAR_DOOR")

    @property
    def liftgate_locked(self) -> bool | None:
        return self._lock_state("LOCK_STATE_TRUNK_LID")

    @property
    def liftgate_open(self) -> bool | None:
        return self._open_state("OPEN_STATE_TRUNK_LID")

    @property
    def front_left_window_open(self) -> bool | None:
        return self._window_open_state("STATE_LEFT_FRONT_WINDOW")

    @property
    def front_right_window_open(self) -> bool | None:
        return self._window_open_state("STATE_RIGHT_FRONT_WINDOW")

    @property
    def rear_left_window_open(self) -> bool | None:
        return self._window_open_state("STATE_LEFT_REAR_WINDOW")

    @property
    def rear_right_window_open(self) -> bool | None:
        return self._window_open_state("STATE_RIGHT_REAR_WINDOW")

    @property
    def sunroof_open(self) -> bool | None:
        return self._window_open_state("STATE_SUN_ROOF_MOTOR_COVER")

    @property
    def roof_cover_open(self) -> bool | None:
        return self._window_open_state("STATE_ROOF_COVER_WINDOW")

    def _is_door_unlocked(self, field_name: str) -> bool:
        field = self._get_legacy_access_field(field_name)
        return field is not None and field.value != LockState.LOCKED.value

    def _is_door_open(self, field_name: str) -> bool:
        field = self._get_legacy_access_field(field_name)
        return field is not None and field.value != DoorState.CLOSED.value

    @property
    def any_door_unlocked(self) -> bool:
        doors = [
            "LOCK_STATE_LEFT_FRONT_DOOR", "LOCK_STATE_LEFT_REAR_DOOR",
            "LOCK_STATE_RIGHT_FRONT_DOOR", "LOCK_STATE_RIGHT_REAR_DOOR",
        ]
        return any(self._is_door_unlocked(d) for d in doors)

    @property
    def any_door_open(self) -> bool:
        doors = [
            "OPEN_STATE_LEFT_FRONT_DOOR", "OPEN_STATE_LEFT_REAR_DOOR",
            "OPEN_STATE_RIGHT_FRONT_DOOR", "OPEN_STATE_RIGHT_REAR_DOOR",
        ]
        return any(self._is_door_open(d) for d in doors)

    @property
    def trunk_unlocked(self) -> bool:
        return self._is_door_unlocked("LOCK_STATE_TRUNK_LID")

    @property
    def trunk_open(self) -> bool:
        return self._is_door_open("OPEN_STATE_TRUNK_LID")

    @property
    def hood_open(self) -> bool:
        return self._is_door_open("OPEN_STATE_HOOD")

    @property
    def hood_open_state(self) -> bool | None:
        return self._open_state("OPEN_STATE_HOOD")

    @property
    def lock_status(self) -> str:
        """Aggregate four door locks and the liftgate without inference."""
        states = [
            self.front_left_door_locked,
            self.front_right_door_locked,
            self.rear_left_door_locked,
            self.rear_right_door_locked,
            self.liftgate_locked,
        ]
        known = {state for state in states if state is not None}
        if len(known) > 1:
            return "mixed"
        if any(state is None for state in states):
            return "unknown"
        return "locked" if known == {True} else "unlocked"

    @property
    def closure_status(self) -> str:
        """Aggregate four door closures and the liftgate without inference."""
        states = [
            self.front_left_door_open,
            self.front_right_door_open,
            self.rear_left_door_open,
            self.rear_right_door_open,
            self.liftgate_open,
        ]
        if any(state is True for state in states):
            return "open"
        if all(state is False for state in states):
            return "closed"
        return "unknown"

    @property
    def open_access_points(self) -> list[str]:
        """Return explicitly open doors and liftgate in stable order."""
        closures = {
            "front_left_door": self.front_left_door_open,
            "front_right_door": self.front_right_door_open,
            "rear_left_door": self.rear_left_door_open,
            "rear_right_door": self.rear_right_door_open,
            "liftgate": self.liftgate_open,
        }
        return [name for name, is_open in closures.items() if is_open is True]

    @property
    def open_windows(self) -> list[str]:
        """Return explicitly open ordinary windows in stable order."""
        windows = {
            "front_left_window": self.front_left_window_open,
            "front_right_window": self.front_right_window_open,
            "rear_left_window": self.rear_left_window_open,
            "rear_right_window": self.rear_right_window_open,
        }
        return [name for name, is_open in windows.items() if is_open is True]

    def _access_status(self) -> str:
        """Return the primary doors/liftgate state from explicit telemetry."""
        if self._vehicle_data and self._vehicle_data.duplicate_doors:
            return "unknown"
        closures = [
            self.front_left_door_open,
            self.front_right_door_open,
            self.rear_left_door_open,
            self.rear_right_door_open,
            self.liftgate_open,
        ]
        if any(state is True for state in closures):
            return "open"
        if not all(state is False for state in closures):
            return "unknown"

        locks = [
            self.front_left_door_locked,
            self.front_right_door_locked,
            self.rear_left_door_locked,
            self.rear_right_door_locked,
            self.liftgate_locked,
        ]
        if not all(state is not None for state in locks):
            return "unknown"
        if all(state is True for state in locks):
            return "locked"
        return "unlocked"

    @property
    def secure(self) -> bool | None:
        """Return whether access closures, glazing, and sunroof are secure."""
        access_status = self._access_status()
        locked = (
            True if access_status == "locked"
            else False if access_status in ("unlocked", "open")
            else None
        )
        required = [
            locked,
            None if self.front_left_window_open is None else not self.front_left_window_open,
            None if self.front_right_window_open is None else not self.front_right_window_open,
            None if self.rear_left_window_open is None else not self.rear_left_window_open,
            None if self.rear_right_window_open is None else not self.rear_right_window_open,
            None if self.sunroof_open is None else not self.sunroof_open,
        ]
        if any(state is False for state in required):
            return False
        if self._vehicle_data and self._vehicle_data.duplicate_windows:
            return None
        if all(state is True for state in required):
            return True
        return None

    @property
    def sensor_access(self) -> tuple[bool | None, bool | None]:
        """Return doors locked and ordinary windows closed for Home Assistant."""
        if not self.status_available or not self._vehicle_data:
            return None, None
        locked = {"locked": True, "open": False, "unlocked": False}.get(self._access_status())
        if self._vehicle_data.duplicate_windows:
            return locked, None
        windows = (self.front_left_window_open, self.front_right_window_open,
                   self.rear_left_window_open, self.rear_right_window_open)
        if True in windows:
            return locked, False
        return locked, None if None in windows else True

    @property
    def access_state(self) -> dict[str, object]:
        """Return structured, tri-state vehicle access information."""
        return {
            "state": self._access_status(),
            "open_access_points": self.open_access_points,
            "secure": self.secure,
            "doors": {
                "front_left": {"locked": self.front_left_door_locked, "open": self.front_left_door_open},
                "front_right": {"locked": self.front_right_door_locked, "open": self.front_right_door_open},
                "rear_left": {"locked": self.rear_left_door_locked, "open": self.rear_left_door_open},
                "rear_right": {"locked": self.rear_right_door_locked, "open": self.rear_right_door_open},
            },
            "liftgate": {"locked": self.liftgate_locked, "open": self.liftgate_open},
            "hood": {"open": self.hood_open_state},
            "windows": {
                "front_left": self.front_left_window_open,
                "front_right": self.front_right_window_open,
                "rear_left": self.rear_left_window_open,
                "rear_right": self.rear_right_window_open,
            },
            "open_windows": self.open_windows,
            "sunroof_open": self.sunroof_open,
            "roof_cover_open": self.roof_cover_open,
        }

    @property
    def doors_trunk_status(self) -> str:
        if self.any_door_open or self.trunk_open:
            return "Open"
        if self.any_door_unlocked or self.trunk_unlocked:
            return "Closed"
        return "Locked"

    # --- Windows ---

    def _is_window_open(self, field_name: str) -> bool:
        field = self._get_legacy_access_field(field_name)
        return field is not None and field.value != WindowState.CLOSED.value

    @property
    def any_window_open(self) -> bool:
        windows = [
            "STATE_LEFT_FRONT_WINDOW", "STATE_LEFT_REAR_WINDOW",
            "STATE_RIGHT_FRONT_WINDOW", "STATE_RIGHT_REAR_WINDOW",
        ]
        return any(self._is_window_open(w) for w in windows)

    # --- Maintenance ---

    @property
    def service_inspection_days(self) -> int | None:
        field = self._get_field("MAINTENANCE_INTERVAL_TIME_TO_INSPECTION")
        return parse_int(field.value) if field else None

    @property
    def service_inspection_km(self) -> int | None:
        field = self._get_field("MAINTENANCE_INTERVAL_DISTANCE_TO_INSPECTION")
        return parse_int(field.value) if field else None

    @property
    def oil_change_days(self) -> int | None:
        field = self._get_field("MAINTENANCE_INTERVAL_TIME_TO_OIL_CHANGE")
        return parse_int(field.value) if field else None

    @property
    def oil_change_km(self) -> int | None:
        field = self._get_field("MAINTENANCE_INTERVAL_DISTANCE_TO_OIL_CHANGE")
        return parse_int(field.value) if field else None

    # --- Engine / Range ---

    @property
    def car_type(self) -> str | None:
        state = self._get_state("carType")
        return state["value"] if state else None

    @property
    def primary_engine_type(self) -> str | None:
        state = self._get_state("engineTypeFirstEngine")
        return state["value"] if state else None

    @property
    def primary_engine_range(self) -> int | None:
        state = self._get_state("primaryEngineRange")
        return parse_int(state["value"]) if state else None

    @property
    def secondary_engine_type(self) -> str | None:
        state = self._get_state("engineTypeSecondEngine")
        return state["value"] if state else None

    @property
    def secondary_engine_range(self) -> int | None:
        state = self._get_state("secondaryEngineRange")
        return parse_int(state["value"]) if state else None

    # --- Charging (EV/PHEV) ---

    @property
    def state_of_charge(self) -> int | None:
        state = self._get_state("stateOfCharge")
        return parse_int(state["value"]) if state else None

    @property
    def charging_state(self) -> str | None:
        state = self._get_state("chargingState")
        return state["value"] if state else None

    @property
    def charging_mode(self) -> str | None:
        state = self._get_state("chargeMode")
        return state["value"] if state else None

    @property
    def charging_power(self) -> float | None:
        state = self._get_state("chargingPower")
        return parse_float(state["value"]) if state else None

    @property
    def remaining_charging_time(self) -> int | None:
        state = self._get_state("remainingChargingTime")
        return parse_int(state["value"]) if state else None

    @property
    def plug_state(self) -> str | None:
        state = self._get_state("plugState")
        return state["value"] if state else None

    @property
    def plug_lock_state(self) -> str | None:
        state = self._get_state("plugLockState")
        return state["value"] if state else None

    # --- Climate ---

    @property
    def climatisation_state(self) -> str | None:
        state = self._get_state("climatisationState")
        return state["value"] if state else None

    # --- Trip data ---

    @property
    def trip_shortterm(self) -> TripDataResponse | None:
        return self._trip_shortterm

    @property
    def trip_longterm(self) -> TripDataResponse | None:
        return self._trip_longterm

    # --- Actions ---

    def action_observation(self, action: str) -> tuple[datetime | None, bool | None]:
        """Return the domain capture time and whether it proves the target state."""
        if not self._vehicle_data:
            return None, None
        if action in ("lock", "unlock"):
            if self._vehicle_data.duplicate_doors:
                return None, None
            field = self._get_field("LOCK_STATE_LEFT_FRONT_DOOR")
            stamp = field.measure_time if field else None
            # The legacy doors_trunk_status defaults to Locked on missing data.
            status = self.lock_status
            matches = None
            if status in ("locked", "unlocked") and self.closure_status == "closed":
                matches = status == ("locked" if action == "lock" else "unlocked")
        else:
            domain, _, operation = action.partition("_")
            state = self._vehicle_data.thermal_states.get(domain, {})
            stamp = state.get("measure_time")
            value = state.get("value")
            active = ("heating", "cooling", "ventilation") if domain == "climate" else ("heating",)
            matches = None
            if value == "off" or value in active:
                matches = (value in active) == (operation == "start")
        try:
            captured = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            return None, None
        return (captured, matches) if captured.tzinfo else (None, None)

    def confirmation_status(
        self, action: str, sent_at: datetime, previous: datetime | None, now: datetime
    ) -> str:
        """Only a new, explicit observation can confirm or contradict a command."""
        captured, matches = self.action_observation(action)
        if (
            matches is None or captured is None
            or not sent_at < captured <= now
            or (previous is not None and captured <= previous)
        ):
            return "sent_unconfirmed"
        return "confirmed" if matches else "pending"

    @_idempotent_action_retry
    async def lock(self) -> None:
        await self._auth.set_vehicle_lock(self.vin, lock=True)

    # Not retried: unlocking twice resets auto-lock, fires duplicate
    # notifications, and burns S-PIN security tokens against the rate budget.
    async def unlock(self) -> None:
        await self._auth.set_vehicle_lock(self.vin, lock=False)

    async def start_climatisation(self, temp_c: float = 21.0) -> None:
        if not MIN_CLIMATE_TEMP_C <= temp_c <= MAX_CLIMATE_TEMP_C:
            raise ActionFailedError(
                f"Temperature must be between {MIN_CLIMATE_TEMP_C} and {MAX_CLIMATE_TEMP_C}°C, got {temp_c}"
            )
        # Not retried: re-sending may restart the cycle and reset target temp.
        await self._auth.start_climate_control(self.vin, temp_c=temp_c)

    @_idempotent_action_retry
    async def stop_climatisation(self) -> None:
        await self._auth.stop_climate_control(self.vin)

    async def start_preheater(self, duration: int = 30) -> None:
        if not MIN_HEATER_DURATION_MIN <= duration <= MAX_HEATER_DURATION_MIN:
            raise ActionFailedError(
                f"Duration must be between {MIN_HEATER_DURATION_MIN} and {MAX_HEATER_DURATION_MIN} min, got {duration}"
            )
        # Not retried: re-sending resets the heater timer (extends duration).
        await self._auth.start_preheater(self.vin, duration=duration)

    @_idempotent_action_retry
    async def stop_preheater(self) -> None:
        await self._auth.stop_preheater(self.vin)

    def _access_label(self, strict: bool) -> str:
        # Keep the existing REST shape and labels, but never use a legacy
        # default as evidence for operator output or notifications.
        if strict and self.sensor_access[0] is None:
            return "Unknown"
        return self.doors_trunk_status

    def get_brief(self, *, strict: bool = False) -> dict[str, str]:
        """Return only the 3 most important fields: locked status, position, range."""
        data: dict[str, str] = {}
        data["vehicle"] = f"{self.title or self.vin}"
        data["locked"] = self._access_label(strict)

        pos = self.position
        if has_coordinates(pos):
            data["position"] = f"{pos['latitude']}, {pos['longitude']}"
            data["maps"] = f"https://www.google.com/maps?q={pos['latitude']},{pos['longitude']}"
        elif self.is_moving:
            data["position"] = "Vehicle is moving"
        else:
            data["position"] = "Unknown"

        if self.range_km is not None:
            data["range"] = f"{self.range_km} km"
        if self.state_of_charge is not None:
            data["battery"] = f"{self.state_of_charge}%"
        elif self.tank_level is not None:
            data["fuel"] = f"{self.tank_level}%"

        return data

    @property
    def warning_lights(self) -> dict:
        """Warning lamps from the last shared read; no extra provider request."""
        state = self._get_state("warningLights") if self.status_available else None
        items = state["value"] if state else None
        return {
            "available": items is not None,
            "count": len(items) if items is not None else None,
            "items": items,
            "captured_at": state.get("measure_time") if state else None,
        }

    def get_dashboard(self, *, strict: bool = False) -> dict[str, object]:
        """Return a dict of human-readable vehicle status fields."""
        data: dict[str, object] = {}
        data["vehicle"] = f"{self.title} - {self.model} ({self.model_year})"
        data["vin"] = self.vin
        data["warning_lights"] = self.warning_lights

        if self.mileage is not None:
            data["mileage"] = f"{self.mileage:,} km"
        if self.range_km is not None:
            data["range"] = f"{self.range_km} km"
        if self.tank_level is not None:
            data["fuel_level"] = f"{self.tank_level}%"
        if self.oil_level is not None:
            data["oil_level"] = f"{self.oil_level}%"
        if self.adblue_range is not None:
            data["adblue_range"] = f"{self.adblue_range} km"

        pos = self.position
        if has_coordinates(pos):
            data["position"] = f"{pos['latitude']}, {pos['longitude']}"
        elif self.is_moving:
            data["position"] = "Vehicle is moving"

        data["doors_trunk"] = self._access_label(strict)
        data["windows"] = "Open" if self.any_window_open else "Closed"
        data["access"] = self.access_state
        if self.hood_open:
            data["hood"] = "Open"

        if self.primary_engine_type:
            data["primary_engine"] = f"{self.primary_engine_type}"
            if self.primary_engine_range is not None:
                data["primary_engine"] += f" ({self.primary_engine_range} km)"
        if self.secondary_engine_type:
            data["secondary_engine"] = f"{self.secondary_engine_type}"
            if self.secondary_engine_range is not None:
                data["secondary_engine"] += f" ({self.secondary_engine_range} km)"

        if self.state_of_charge is not None:
            data["battery_soc"] = f"{self.state_of_charge}%"
        if self.charging_state:
            data["charging"] = self.charging_state
        if self.charging_power:
            data["charging_power"] = f"{self.charging_power} kW"
        if self.remaining_charging_time:
            hours = self.remaining_charging_time // 60
            minutes = self.remaining_charging_time % 60
            data["charging_remaining"] = f"{hours}h {minutes}min"
        if self.plug_state:
            data["plug"] = self.plug_state

        if self.service_inspection_days is not None and self.service_inspection_km is not None:
            data["inspection_due"] = f"{self.service_inspection_days} days / {self.service_inspection_km} km"
        if self.oil_change_days is not None and self.oil_change_km is not None:
            data["oil_change_due"] = f"{self.oil_change_days} days / {self.oil_change_km} km"

        if self.climatisation_state:
            data["climatisation"] = self.climatisation_state

        if self._trip_shortterm:
            trip = self._trip_shortterm
            parts = []
            if trip.average_speed is not None:
                parts.append(f"avg {trip.average_speed} km/h")
            if trip.average_fuel_consumption is not None:
                parts.append(f"{trip.average_fuel_consumption} L/100km")
            if trip.mileage is not None:
                parts.append(f"{trip.mileage} km")
            if parts:
                data["trip_short"] = " | ".join(parts)

        return data

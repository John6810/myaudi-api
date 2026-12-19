"""Vehicle actions - lock, unlock, climate control, preheater, charge mode."""

import json
import logging
from hashlib import sha512

from .api import AudiAPI
from .endpoints import AudiEndpoints
from .exceptions import SpinRequiredError, TemperaturePrecisionError
from .utils import to_byte_array

_LOGGER = logging.getLogger(__name__)


def validate_climate_precision(temp_c: float, api_level: int) -> None:
    """MBB's integer decikelvin format represents tenths of a degree only."""
    if api_level != 1 and round(temp_c, 1) != temp_c:
        raise TemperaturePrecisionError()


class AudiVehicleActions:
    """Handles all write/action vehicle API calls."""

    def __init__(
        self,
        api: AudiAPI,
        endpoints: AudiEndpoints,
        bearer_token: dict,
        vw_token: dict,
        xclient_id: str,
        country: str,
        spin: str | None,
        api_level: int,
    ):
        self._api = api
        self._endpoints = endpoints
        self._bearer_token = bearer_token
        self._vw_token = vw_token
        self._xclient_id = xclient_id
        self._country = country
        self._type = "Audi"
        self._spin = spin
        self._api_level = api_level

    async def set_vehicle_lock(self, vin: str, lock: bool) -> None:
        """Lock or unlock the vehicle. Requires S-PIN."""
        if self._api_level == 1:
            # CARIAD path: plaintext S-PIN in the JSON body, IDK bearer token
            # (same token as climatisation). Replaces the legacy rlu_v1
            # rolesrights challenge + SHA-512 hash + XML flow, which returns
            # 403 on CARIAD EVs (e.g. Q4 e-tron) where the rlu_v1 service is
            # not provisioned. Verb path: /vehicle/v1/vehicles/{vin}/access/{lock|unlock}.
            if self._spin is None:
                raise SpinRequiredError("S-PIN is required for this action (lock/unlock)")
            headers = {
                "Authorization": "Bearer " + self._bearer_token["access_token"],
                "Content-Type": "application/json",
            }
            await self._api.request(
                "POST",
                self._endpoints.cariad_url_for_vin(
                    vin, "access/" + ("lock" if lock else "unlock")
                ),
                headers=headers, data=json.dumps({"spin": self._spin}),
                single_attempt=True,
            )
            return

        # Legacy MBB (api_level 0): rolesrights challenge + hashed S-PIN + XML.
        security_token = await self._get_security_token(
            vin, "rlu_v1/operations/" + ("LOCK" if lock else "UNLOCK")
        )
        headers = self._get_vehicle_action_header(
            "application/vnd.vwg.mbb.RemoteLockUnlock_v1_0_0+xml", security_token
        )
        await self._api.request(
            "POST",
            "{home}/api/bs/rlu/v1/vehicles/{vin}/{action}".format(
                home=await self._endpoints.home_region_setter(vin.upper()),
                vin=vin.upper(),
                action="lock" if lock else "unlock",
            ),
            headers=headers, data=None,
            single_attempt=True,
        )

    async def start_climate_control(self, vin: str, temp_c: float = 21.0) -> None:
        """Start climate control at the given temperature."""
        if self._api_level == 1:
            data = json.dumps({
                "climatisationMode": "comfort",
                "targetTemperature": int(temp_c) if temp_c == int(temp_c) else temp_c,
                "targetTemperatureUnit": "celsius",
                "climatisationWithoutExternalPower": True,
                "climatizationAtUnlock": False,
                "windowHeatingEnabled": False,
                "zoneFrontLeftEnabled": True,
                "zoneFrontRightEnabled": True,
                "zoneRearLeftEnabled": False,
                "zoneRearRightEnabled": False,
            })
            headers = {"Authorization": "Bearer " + self._bearer_token["access_token"]}
            await self._api.request(
                "POST",
                self._endpoints.cariad_url_for_vin(vin, "climatisation/start"),
                headers=headers, data=data,
                single_attempt=True,
            )
        else:
            # Legacy MBB API expects temperature in deciKelvin:
            # Celsius → Kelvin: +273.15, then ×10 for deciKelvin (e.g. 21°C → 2941)
            validate_climate_precision(temp_c, self._api_level)
            target_temp = round(temp_c * 10) + 2731
            data = json.dumps({
                "action": {
                    "type": "startClimatisation",
                    "settings": {
                        "targetTemperature": target_temp,
                        "climatisationWithoutHVpower": True,
                        "heaterSource": "electric",
                        "climaterElementSettings": {
                            "isClimatisationAtUnlock": False,
                            "isMirrorHeatingEnabled": False,
                        },
                    },
                }
            })
            headers = self._get_vehicle_action_header("application/json", None)
            await self._api.request(
                "POST",
                "{home}/fs-car/bs/climatisation/v1/{type}/{country}/vehicles/{vin}/climater/actions".format(
                    home=await self._endpoints.home_region(vin.upper()),
                    type=self._type, country=self._country, vin=vin.upper(),
                ),
                headers=headers, data=data,
                single_attempt=True,
            )

    async def stop_climate_control(self, vin: str) -> None:
        """Stop climate control."""
        if self._api_level == 1:
            headers = {"Authorization": "Bearer " + self._bearer_token["access_token"]}
            await self._api.request(
                "POST",
                self._endpoints.cariad_url_for_vin(vin, "climatisation/stop"),
                headers=headers, data=None,
                single_attempt=True,
            )
        else:
            data = '{"action":{"type": "stopClimatisation"}}'
            headers = self._get_vehicle_action_header("application/json", None)
            await self._api.request(
                "POST",
                "{home}/fs-car/bs/climatisation/v1/{type}/{country}/vehicles/{vin}/climater/actions".format(
                    home=await self._endpoints.home_region(vin.upper()),
                    type=self._type, country=self._country, vin=vin.upper(),
                ),
                headers=headers, data=data,
                single_attempt=True,
            )

    async def start_preheater(self, vin: str, duration: int = 30) -> None:
        """Start auxiliary heater for the given duration (minutes)."""
        data = json.dumps({"duration_min": duration, "spin": self._spin})
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer " + self._bearer_token["access_token"],
            "User-Agent": AudiAPI.HDR_USER_AGENT,
            "Content-Type": "application/json; charset=utf-8",
        }
        await self._api.request(
            "POST",
            self._endpoints.cariad_url_for_vin(vin, "auxiliaryheating/start"),
            headers=headers, data=data,
            single_attempt=True,
        )

    async def stop_preheater(self, vin: str) -> None:
        """Stop auxiliary heater."""
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer " + self._bearer_token["access_token"],
            "User-Agent": AudiAPI.HDR_USER_AGENT,
            "Content-Type": "application/json; charset=utf-8",
        }
        await self._api.request(
            "POST",
            self._endpoints.cariad_url_for_vin(vin, "auxiliaryheating/stop"),
            headers=headers, data=None,
            single_attempt=True,
        )

    # --- Security helpers ---

    async def _get_security_token(self, vin: str, action: str) -> str:
        headers = {
            "User-Agent": "okhttp/3.7.0",
            "X-App-Version": "3.14.0",
            "X-App-Name": "myAudi",
            "Accept": "application/json",
            "Authorization": "Bearer " + self._vw_token.get("access_token"),
        }
        body = await self._api.request(
            "GET",
            "{home}/api/rolesrights/authorization/v2/vehicles/{vin}/services/{action}/security-pin-auth-requested".format(
                home=await self._endpoints.home_region_setter(vin.upper()),
                vin=vin.upper(), action=action,
            ),
            headers=headers, data=None,
        )
        sec_token = body["securityPinAuthInfo"]["securityToken"]
        challenge = body["securityPinAuthInfo"]["securityPinTransmission"]["challenge"]

        pin_hash = self._generate_security_pin_hash(challenge)
        data = {
            "securityPinAuthentication": {
                "securityPin": {
                    "challenge": challenge,
                    "securityPinHash": pin_hash,
                },
                "securityToken": sec_token,
            }
        }
        headers["Content-Type"] = "application/json"
        body = await self._api.request(
            "POST",
            "{home}/api/rolesrights/authorization/v2/security-pin-auth-completed".format(
                home=await self._endpoints.home_region_setter(vin.upper())
            ),
            headers=headers, data=json.dumps(data),
            single_attempt=True,
        )
        return body["securityToken"]

    def _generate_security_pin_hash(self, challenge: str) -> str:
        if self._spin is None:
            raise SpinRequiredError("S-PIN is required for this action (lock/unlock)")
        pin = to_byte_array(self._spin)
        byte_challenge = to_byte_array(challenge)
        b = bytes(pin + byte_challenge)
        return sha512(b).hexdigest().upper()

    def _get_vehicle_action_header(self, content_type: str, security_token: str | None) -> dict:
        headers = {
            "User-Agent": AudiAPI.HDR_USER_AGENT,
            "X-App-Version": AudiAPI.HDR_XAPP_VERSION,
            "X-App-Name": "myAudi",
            "Authorization": "Bearer " + self._vw_token.get("access_token"),
            "Accept-charset": "UTF-8",
            "Content-Type": content_type,
            "Accept": "application/json",
        }
        if security_token:
            headers["x-securityToken"] = security_token
        return headers

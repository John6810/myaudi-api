"""Integration tests using aioresponses to mock the HTTP layer.

These tests exercise the real code path from AudiVehicleClient/AudiVehicleActions
through AudiAPI down to the HTTP layer, with only the network mocked.
"""

import asyncio
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
import pytest_asyncio
from aioresponses import aioresponses
from yarl import URL

from audi_connect.actions import AudiVehicleActions
from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.client import AudiVehicleClient
from audi_connect.endpoints import AudiEndpoints
from audi_connect.exceptions import AccessTokenRejected, AuthenticationError, RequestTimeoutError
from audi_connect.vehicle import AudiVehicle

pytestmark = pytest.mark.usefixtures("mock_response_writer")


@pytest_asyncio.fixture
async def session():
    """Create a real aiohttp session (requests will be intercepted by aioresponses)."""
    s = aiohttp.ClientSession()
    yield s
    await s.close()


@pytest_asyncio.fixture
async def api(session):
    a = AudiAPI(session)
    a.use_token({"access_token": "test_bearer"})
    a.set_xclient_id("test_xclient")
    return a


@pytest_asyncio.fixture
async def endpoints(api):
    return AudiEndpoints(api, country="DE", api_level=1)


@pytest_asyncio.fixture
async def client(api, endpoints):
    return AudiVehicleClient(
        api=api,
        endpoints=endpoints,
        bearer_token={"access_token": "test_bearer"},
        vw_token={"access_token": "test_vw"},
        audi_token={"access_token": "test_audi"},
        xclient_id="test_xclient",
        country="DE",
        language="de",
        api_level=1,
    )


@pytest_asyncio.fixture
async def actions(api, endpoints):
    return AudiVehicleActions(
        api=api,
        endpoints=endpoints,
        bearer_token={"access_token": "test_bearer"},
        vw_token={"access_token": "test_vw"},
        xclient_id="test_xclient",
        country="DE",
        spin="1234",
        api_level=1,
    )


class TestClientIntegration:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("status, code, rejected", [
        (401, None, True), (200, "UNAUTHENTICATED", True),
        (429, "UNAUTHENTICATED", False), (503, None, False), (200, "INTERNAL", False),
    ])
    async def test_graphql_auth_classification(self, client, status, code, rejected):
        with aioresponses() as mock:
            mock.post("https://app-api.live-my.audi.com/vgql/v1/graphql",
                      status=status, payload={"errors": [{"extensions": {"code": code}}]})
            with pytest.raises(AuthenticationError) as caught:
                await client.get_vehicle_list()
            assert isinstance(caught.value, AccessTokenRejected) is rejected

    @pytest.mark.asyncio
    async def test_get_vehicle_list(self, client):
        graphql_response = {
            "data": {
                "userVehicles": [
                    {
                        "vin": "WAUINTEGRATION01",
                        "csid": "cs1",
                        "nickname": "Test Car",
                        "vehicle": {
                            "media": {"shortName": "A4", "longName": "Audi A4"},
                            "core": {"modelYear": "2024"},
                        },
                    }
                ]
            }
        }

        with aioresponses() as m:
            m.post(
                "https://app-api.live-my.audi.com/vgql/v1/graphql",
                payload=graphql_response,
            )
            vehicles = await client.get_vehicle_list()

        assert len(vehicles) == 1
        assert vehicles[0]["vin"] == "WAUINTEGRATION01"
        assert vehicles[0]["nickname"] == "Test Car"

    @pytest.mark.asyncio
    async def test_get_stored_vehicle_data(self, client):
        import re
        vehicle_data = {
            "fuelStatus": {
                "rangeStatus": {
                    "value": {
                        "totalRange_km": 450,
                        "carType": "hybrid",
                        "carCapturedTimestamp": "2024-06-15T10:00:00Z",
                    }
                }
            }
        }

        with aioresponses() as m:
            # URL contains query params with comma-separated jobs that get encoded
            m.get(
                re.compile(r"https://emea\.bff\.cariad\.digital/vehicle/v1/vehicles/WAUTEST/selectivestatus.*"),
                payload=vehicle_data,
            )
            result = await client.get_stored_vehicle_data("wautest")

        assert result["fuelStatus"]["rangeStatus"]["value"]["totalRange_km"] == 450

    @pytest.mark.asyncio
    async def test_get_stored_position(self, client):
        position_data = {
            "data": {
                "lat": 50.8503,
                "lon": 4.3517,
                "carCapturedTimestamp": "2024-06-15T10:00:00Z",
            }
        }

        with aioresponses() as m:
            m.get(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/parkingposition",
                payload=position_data,
            )
            result = await client.get_stored_position("wautest")

        assert result["data"]["lat"] == 50.8503

    @pytest.mark.asyncio
    async def test_get_stored_position_returns_none_on_error(self, client):
        with aioresponses() as m:
            m.get(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/parkingposition",
                status=404,
            )
            result = await client.get_stored_position("wautest")

        assert result is None


class TestActionsIntegration:
    @pytest.mark.asyncio
    async def test_start_climate_cariad(self, actions):
        with aioresponses() as m:
            m.post(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/climatisation/start",
                payload={"status": "accepted"},
            )
            await actions.start_climate_control("wautest", temp_c=22.0)

        # Verify the request was made
        assert len(m.requests) == 1

    @pytest.mark.asyncio
    async def test_stop_climate_cariad(self, actions):
        with aioresponses() as m:
            m.post(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/climatisation/stop",
                payload={"status": "accepted"},
            )
            await actions.stop_climate_control("wautest")

    @pytest.mark.asyncio
    async def test_start_preheater(self, actions):
        with aioresponses() as m:
            m.post(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/auxiliaryheating/start",
                payload={"status": "accepted"},
            )
            await actions.start_preheater("wautest", duration=30)

    @pytest.mark.asyncio
    async def test_stop_preheater(self, actions):
        with aioresponses() as m:
            m.post(
                "https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/auxiliaryheating/stop",
                payload={"status": "accepted"},
            )
            await actions.stop_preheater("wautest")


@pytest.mark.parametrize("command, path, timeout_attempts", [
    ("lock", "access/lock", 3),
    ("unlock", "access/unlock", 1),
    ("start_climatisation", "climatisation/start", 1),
    ("stop_climatisation", "climatisation/stop", 3),
    ("start_preheater", "auxiliaryheating/start", 1),
    ("stop_preheater", "auxiliaryheating/stop", 3),
])
class TestVehicleActionRetry:
    """Count actual POSTs across both the vehicle and transport retry layers."""

    @pytest.fixture(autouse=True)
    def skip_backoff(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status,body,expected", [
        (200, "", "sent"), (202, " ", "sent"), (204, "", "sent"),
        (202, '{"id":', "sent_unconfirmed"),
    ])
    async def test_command_acknowledgement(self, api, actions, command, path, timeout_attempts,
                                           status, body, expected, monkeypatch):
        import server

        auth = AudiAuth(api, country="DE")
        auth._actions = actions
        car = AudiVehicle(auth, {"vin": "DEMO"})
        client = server.AudiClient()
        client.vehicles = [car]
        monkeypatch.setattr(server, "client", client)
        invalidated = Mock(wraps=client.invalidate_cache)
        monkeypatch.setattr(client, "invalidate_cache", invalidated)
        url = f"https://emea.bff.cariad.digital/vehicle/v1/vehicles/DEMO/{path}"
        with aioresponses() as mock:
            mock.post(url, status=status, body=body, repeat=True)
            result = await server._track_action(command, car, getattr(car, command), False)
            assert result["status"] == expected
            assert sum(map(len, mock.requests.values())) == 1
            invalidated.assert_called_once_with(car)


    @pytest.mark.asyncio
    async def test_truncated_body_is_not_replayed(self, api, actions, command, path, timeout_attempts, monkeypatch):
        import server

        auth = AudiAuth(api, country="DE")
        auth._actions = actions
        car = AudiVehicle(auth, {"vin": "DEMO"})
        client = server.AudiClient()
        client.vehicles = [car]
        monkeypatch.setattr(server, "client", client)
        client.invalidate_cache = Mock()
        client.update_vehicles = AsyncMock()
        url = f"https://emea.bff.cariad.digital/vehicle/v1/vehicles/DEMO/{path}"
        monkeypatch.setattr(aiohttp.ClientResponse, "text", AsyncMock(side_effect=aiohttp.ClientPayloadError()))
        with aioresponses() as mock:
            mock.post(url, status=202, repeat=True)
            result = await server._track_action(command, car, getattr(car, command), True)
            assert result["status"] == "sent_unconfirmed"
            assert sum(map(len, mock.requests.values())) == 1
            client.invalidate_cache.assert_called_once_with(car)
            client.update_vehicles.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", ["timeout", 403, 429, "cancelled"])
    async def test_post_attempts(self, api, actions, command, path, timeout_attempts, failure):
        auth = AudiAuth(api, country="DE")
        auth._actions = actions
        vehicle = AudiVehicle(auth, {"vin": "WAUTEST"})
        url = f"https://emea.bff.cariad.digital/vehicle/v1/vehicles/WAUTEST/{path}"

        def cancel_request(url, **kwargs):
            raise asyncio.CancelledError

        with aioresponses() as m:
            if failure == "timeout":
                m.post(url, exception=TimeoutError(), repeat=True)
                expected_error = RequestTimeoutError
            elif failure == "cancelled":
                m.post(url, callback=cancel_request, repeat=True)
                expected_error = asyncio.CancelledError
            else:
                m.post(url, status=failure, repeat=True)
                expected_error = aiohttp.ClientResponseError

            with pytest.raises(expected_error) as exc:
                await getattr(vehicle, command)()
            if isinstance(failure, int):
                assert exc.value.status == failure
            assert len(m.requests[("POST", URL(url))]) == (timeout_attempts if failure == "timeout" else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [307, 308])
async def test_no_action_redirect(actions, status):
    url = "https://emea.bff.cariad.digital/vehicle/v1/vehicles/DEMO/access/unlock"
    with aioresponses() as mock:
        mock.post(url, status=status, headers={"Location": "https://example.com/redirect"})
        mock.post("https://example.com/redirect", payload={})
        with pytest.raises(aiohttp.ClientResponseError) as error:
            await actions.set_vehicle_lock("DEMO", lock=False)
        assert error.value.status == status
        assert mock.requests[("POST", URL(url))][0].kwargs["allow_redirects"] is False


@pytest.mark.asyncio
async def test_legacy_start_timeout_is_not_replayed(actions, monkeypatch):
    monkeypatch.setattr(actions, "_api_level", 0)
    monkeypatch.setattr(actions._endpoints, "home_region", AsyncMock(return_value="https://example.com"))
    url = "https://example.com/fs-car/bs/climatisation/v1/Audi/DE/vehicles/DEMO/climater/actions"
    with aioresponses() as mock:
        mock.post(url, exception=TimeoutError(), repeat=True)
        with pytest.raises(RequestTimeoutError):
            await actions.start_climate_control("DEMO")
        assert len(mock.requests[("POST", URL(url))]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [404, 401, 403, 429, 503, "timeout", "null", "malformed"])
async def test_position_outcomes_reach_vehicle_and_rest(client, monkeypatch, case):
    import server

    auth = AsyncMock()
    auth.get_stored_position = client.get_stored_position
    auth.get_tripdata.return_value = {}
    auth.get_stored_vehicle_data.return_value = {
        "fuelStatus": {"rangeStatus": {"value": {"totalRange_km": 180, "carCapturedTimestamp": "t"}}}
    }
    car = AudiVehicle(auth, {"vin": "DEMO"})
    backend = server.AudiClient()
    backend.vehicles = [car]
    backend.ensure_auth = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "client", backend)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    url = "https://emea.bff.cariad.digital/vehicle/v1/vehicles/DEMO/parkingposition"
    with aioresponses() as mock:
        mock.get(url, payload={"data": {"lat": 1, "lon": 2}})
        await car.update()
        assert car.position is not None
        if case == "timeout":
            mock.get(url, exception=TimeoutError(), repeat=True)
        elif case == "null":
            mock.get(url, body="null")
        elif case == "malformed":
            mock.get(url, payload={"data": None})
        else:
            mock.get(url, status=case)
        result = await server.get_position.__wrapped__(None, vin=car.vin)
    assert car.position is None
    assert result["vehicles"][0]["is_moving"] is (case == 404)
    assert "latitude" not in result["vehicles"][0]
    assert car.get_brief()["position"] == ("Vehicle is moving" if case == 404 else "Unknown")
    assert "maps" not in car.get_brief()


def test_unqueried_vehicle_has_unknown_position():
    assert AudiVehicle(AsyncMock(), {"vin": "DEMO"}).get_brief()["position"] == "Unknown"


class TestAPIRetry:
    @pytest.mark.asyncio
    async def test_get_stops_after_three_timeouts(self, api, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        url = "https://example.com/test"
        with aioresponses() as m:
            m.get(url, exception=TimeoutError(), repeat=True)
            with pytest.raises(RequestTimeoutError):
                await api.get(url)
            assert len(m.requests[("GET", URL(url))]) == 3

    @pytest.mark.asyncio
    async def test_retry_on_timeout(self, api):
        """Verify that the low-level API retries on timeout."""
        with aioresponses() as m:
            # First call times out, second succeeds
            m.get("https://example.com/test", exception=TimeoutError("timeout"))
            m.get("https://example.com/test", payload={"ok": True})

            result = await api.get("https://example.com/test")

        assert result["ok"] is True

    @pytest.mark.asyncio
    async def test_retry_on_connection_error(self, api):
        """Verify retry on connection errors."""
        with aioresponses() as m:
            m.get("https://example.com/test", exception=ConnectionError("refused"))
            m.get("https://example.com/test", payload={"recovered": True})

            result = await api.get("https://example.com/test")

        assert result["recovered"] is True

"""Exercise the CLI entry point with a simulated session and fictional data."""

import logging
import sys
from unittest.mock import AsyncMock, MagicMock, mock_open

import pytest

import main
from audi_connect.exceptions import AssertionRejected, AudiConnectError, DeviceGrantRefused
from audi_connect.vehicle import AudiVehicle


@pytest.fixture
def car(monkeypatch):
    vehicle = MagicMock(spec=AudiVehicle, vin="WAUZZZ8V0FA000001", title="Private nickname", model="Demo")
    vehicle.position = {"latitude": 12.34567, "longitude": -23.45678}
    vehicle.get_dashboard.return_value = {"vin": vehicle.vin, "range": "310 km"}
    vehicle.get_brief.return_value = {"locked": "Locked", "range": "310 km"}
    monkeypatch.setenv("AUDI_USERNAME", "driver@example.invalid")
    monkeypatch.setenv("AUDI_PASSWORD", "dummy-password")
    monkeypatch.setattr(main, "DEFAULT_VIN", None)
    monkeypatch.setattr(main, "create_session", MagicMock())
    monkeypatch.setattr(main, "connect_and_get_vehicles", AsyncMock(return_value=(None, [vehicle])))
    # Keep main's logging setup local to this invocation.
    for handler in logging.getLogger().handlers:
        monkeypatch.setattr(handler, "filters", list(handler.filters))
    for name in ("aiohttp.client", "aiohttp.internal", "aiohttp.web", "aiohttp.access"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "level", logger.level)
    return vehicle


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()


@pytest.mark.parametrize("country, error, reason, browser", [
    ("de", DeviceGrantRefused, "unauthorized_client", True),
    ("DE", AssertionRejected, "invalid assertion headers", True),
    ("US", AssertionRejected, "invalid assertion headers", False),
    ("CN", AssertionRejected, "invalid assertion headers", False),
])
def test_legacy_refusal_guides_without_retry(car, monkeypatch, capsys, country, error, reason, browser):
    monkeypatch.delenv("AUDI_AUTH0_ONLY", raising=False)
    monkeypatch.setattr(main, "cmd_login", AsyncMock())
    main.connect_and_get_vehicles.side_effect = error("private-marker")
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "-c", country, "status", "--brief")
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert reason in out and "private-marker" not in out and "AUDI_PASSWORD" not in out
    assert ("Auth0" in out) is browser
    if browser:
        assert "python main.py -c DE login" in out
    main.connect_and_get_vehicles.assert_awaited_once()
    main.cmd_login.assert_not_awaited()


@pytest.mark.parametrize("country, choice, browser", [
    ("DE", [""], True), ("CA", ["y"], True), ("DE", ["n"], False),
    ("US", [], False), ("CN", [], False),
])
def test_setup_selects_login_offline(car, monkeypatch, capsys, country, choice, browser):
    answers = [country, *choice]
    if not browser:
        answers.extend(["demo@example.invalid", "0"])
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=[*answers, "", ""]))
    secret = MagicMock(side_effect=[""] if browser else ["demo-password", ""])
    monkeypatch.setattr(main.getpass, "getpass", secret)
    monkeypatch.setattr(main.os.path, "exists", lambda path: False)
    writer = mock_open()
    monkeypatch.setattr(main, "open", writer, raising=False)
    run_cli(monkeypatch, "setup")
    config = writer().write.call_args.args[0]
    out = capsys.readouterr().out
    assert f"AUDI_COUNTRY={country}" in config
    if browser:
        assert "AUDI_AUTH0_ONLY=1" in config and "AUDI_API_LEVEL=1" in config
        assert "AUDI_USERNAME" not in config and "AUDI_PASSWORD" not in config
        assert f"-c {country} login" in out and "status --brief" not in out
        secret.assert_called_once()
    else:
        assert "AUDI_AUTH0_ONLY" not in config and "AUDI_API_LEVEL=0" in config
        assert "AUDI_USERNAME=demo@example.invalid" in config and "AUDI_PASSWORD=demo-password" in config
    main.create_session.assert_not_called()


def test_legacy_temperature_rejected_before_connection(car, monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "--api-level", "0", "climate-start", "--temp", "21.55")
    assert exc.value.code == 1
    assert "0.1" in capsys.readouterr().out
    main.connect_and_get_vehicles.assert_not_awaited()
    car.start_climatisation.assert_not_awaited()


@pytest.mark.parametrize("command, method", [
    ("lock", "lock"), ("unlock", "unlock"),
    ("climate-start", "start_climatisation"), ("climate-stop", "stop_climatisation"),
    ("heater-start", "start_preheater"), ("heater-stop", "stop_preheater"),
])
def test_action_output_omits_identity(car, monkeypatch, capsys, caplog, command, method):
    run_cli(monkeypatch, "--vin", car.vin, command, "-v")
    getattr(car, method).assert_awaited_once()
    out, err = capsys.readouterr()
    assert "sent" in out.lower()
    for private in (car.vin, car.title):
        assert private not in out + err + caplog.text


@pytest.mark.parametrize("error", [AudiConnectError, RuntimeError])
def test_verbose_failure_does_not_dump_backend_details(car, monkeypatch, capsys, caplog, error):
    car.lock.side_effect = error(
        f"POST /vehicles/{car.vin}/access/lock for {car.title}: "
        f"Bearer dummy-secret {car.position} driver@example.invalid"
    )
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "lock", "--verbose")
    assert exc.value.code == 1
    car.lock.assert_awaited_once()
    out, err = capsys.readouterr()
    assert (out + err).strip()
    for private in (car.vin, car.title, "dummy-secret", "driver@example.invalid", "12.34567", "-23.45678"):
        assert private not in out + err + caplog.text


@pytest.mark.parametrize("args, expected", [
    (["status"], ["310 km"]),
    (["status", "--brief"], ["Locked", "310 km"]),
    (["position"], ["12.34567", "-23.45678"]),
])
def test_read_output_keeps_requested_data(car, monkeypatch, capsys, args, expected):
    run_cli(monkeypatch, *args)
    car.update.assert_awaited_once()
    out = capsys.readouterr().out
    for value in expected:
        assert value in out
    if args == ["status"]:
        assert car.vin in out and car.title in out


@pytest.mark.parametrize("interactive", [True, False])
def test_device_approval_stays_interactive_not_logged(car, monkeypatch, capsys, caplog, interactive):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: interactive)
    uri = "https://example.invalid/approve"
    code = "DEMO-CODE"

    async def connect(*args, on_verification, auth0_only):
        assert auth0_only is False
        on_verification({
            "verification_uri": uri,
            "verification_uri_complete": f"{uri}?user_code={code}",
            "user_code": code,
            "expires_in": 300,
        })
        return None, [car]

    monkeypatch.setattr(main, "connect_and_get_vehicles", connect)
    run_cli(monkeypatch, "--country", "BE", "status", "--brief")
    out, err = capsys.readouterr()
    for private in (uri, code):
        assert (private in out) is interactive
        assert private not in err + caplog.text
    if not interactive:
        assert "secure terminal" in err

"""Offline tests for legacy password login, including the forced EU refusal."""

import base64
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs

import pytest

from audi_connect.api import AudiAPI
from audi_connect.exceptions import AssertionRejected, AuthenticationError, RequestTimeoutError
from audi_connect.oauth import AudiOAuth

IDP = "https://identity.example.invalid"
IDENTIFIER = '<form action="/identifier"><input type="hidden" name="csrf" value="first"></form>'
PASSWORD = f'<form action="{IDP}/authenticate"><input type="hidden" name="csrf" value="next"></form>'
HMAC_PAGE = '<script>window.form = {"hmac":"aabbcc"};</script>'
TOKENS = {"access_token": "demo-access", "id_token": "demo-id", "refresh_token": "demo-refresh"}


def response(text="", *, location=None, cookie="initial"):
    headers = {"Location": location} if location else {}
    return SimpleNamespace(headers=headers, cookies={"session": cookie}), text


def password_flow(country, language, password_page, exchange):
    api = MagicMock(spec=AudiAPI)
    api.request = AsyncMock(side_effect=[
        {"countries": {"countrySpecifications": {country: {"defaultLanguage": language}}}},
        {"idkClientIDAndroidLive": "demo-client"},
        {"authorization_endpoint": f"{IDP}/authorize", "token_endpoint": f"{IDP}/token"},
        response(IDENTIFIER),
        response(password_page),
        response(location=f"{IDP}/continue"),
        response(location=f"{IDP}/resume"),
        response(location=f"{IDP}/callback", cookie="rotated"),
        response(location="myaudi:///?code=demo%2Bcode%3D"),
        exchange,
    ])
    oauth = AudiOAuth(api, country)
    oauth._calculate_x_qmauth = MagicMock(return_value="demo-header")
    oauth._finalize_session = AsyncMock(return_value={"bearer_token": TOKENS})
    return oauth, api


@pytest.mark.asyncio
@pytest.mark.parametrize("country, language", [("US", "en"), ("CA", "fr"), ("CN", "zh")])
@pytest.mark.parametrize("page", [PASSWORD, HMAC_PAGE], ids=["html-form", "embedded-hmac"])
async def test_password_login_exchanges_redirect_code_with_pkce(country, language, page):
    oauth, api = password_flow(country, language, page, response(json.dumps(TOKENS)))
    result = await oauth.login("demo@example.invalid", "demo-password")

    calls = api.request.await_args_list
    assert f"/market/{country}/{language}?" in calls[1].args[1]
    authorize, identify, authenticate, *redirects, exchange = calls[3:]
    assert authorize.args[:2] == ("GET", f"{IDP}/authorize")
    assert identify.args[:2] == ("POST", f"{IDP}/identifier")
    assert identify.args[2]["email"] == "demo@example.invalid"
    assert authenticate.args[:2] == ("POST", f"{IDP}/authenticate")
    assert authenticate.args[2]["password"] == "demo-password"
    if page == HMAC_PAGE:
        assert authenticate.args[2]["hmac"] == "aabbcc"
        assert authenticate.args[2]["csrf"] == "first"
    else:
        assert authenticate.args[2]["csrf"] == "next"
    assert [call.args[:2] for call in redirects] == [
        ("GET", f"{IDP}/continue"), ("GET", f"{IDP}/resume"), ("GET", f"{IDP}/callback"),
    ]
    assert redirects[-1].kwargs["cookies"] == {"session": "rotated"}
    assert all(call.kwargs["allow_redirects"] is False for call in [authenticate, *redirects, exchange])

    assert exchange.args[:2] == ("POST", f"{IDP}/token")
    assert exchange.kwargs["headers"]["X-QMAuth"] == "demo-header"
    body = parse_qs(exchange.args[2])
    params = authorize.kwargs["params"]
    assert body["client_id"] == [params["client_id"]] == ["demo-client"]
    assert body["redirect_uri"] == [params["redirect_uri"]] == ["myaudi:///"]
    assert body["grant_type"] == ["authorization_code"]
    assert body["code"] == ["demo+code="]
    verifier = body["code_verifier"][0]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    assert params["code_challenge_method"] == "S256"
    assert params["code_challenge"] == base64.urlsafe_b64encode(digest).decode().rstrip("=")

    oauth._finalize_session.assert_awaited_once()
    bearer, config = oauth._finalize_session.await_args.args
    assert bearer == TOKENS
    assert config["language"] == language
    assert result == oauth._finalize_session.return_value


@pytest.mark.asyncio
@pytest.mark.parametrize("exchange, error", [
    (response(json.dumps({"error": "invalid_grant"})), AuthenticationError),
    (RequestTimeoutError("temporary outage"), RequestTimeoutError),
], ids=["exchange-refused", "exchange-timeout"])
async def test_failed_exchange_does_not_finalize(exchange, error):
    oauth, api = password_flow("CA", "fr", PASSWORD, exchange)
    with pytest.raises(error):
        await oauth.login("demo@example.invalid", "demo-password")
    assert api.request.await_args.args[:2] == ("POST", f"{IDP}/token")
    oauth._finalize_session.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("body, expected", [
    (json.dumps({"error": "invalid assertion headers", "trace": "private-marker"}), AssertionRejected),
    (json.dumps({"error": "invalid_grant", "error_description": "invalid assertion headers private-marker"}),
     AuthenticationError),
    ("<html>private-marker</html>", AuthenticationError),
    ("null", AuthenticationError),
], ids=["eu-assertion-refused", "other-grant-error", "non-json", "null"])
async def test_forced_eu_exchange_refusal_is_private(body, expected, caplog):
    oauth, api = password_flow("DE", "de", PASSWORD, response(body))
    with pytest.raises(AuthenticationError) as exc:
        await oauth.login("demo@example.invalid", "demo-password")
    assert type(exc.value) is expected
    assert "private-marker" not in str(exc.value) + caplog.text
    assert api.request.await_count == 10
    assert api.request.await_args.args[:2] == ("POST", f"{IDP}/token")
    oauth._finalize_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_unsupported_password_form_stops_before_password_submission():
    oauth, api = password_flow("US", "en", '<form action="unsupported"></form>', None)
    with pytest.raises(AuthenticationError, match="Unknown form action"):
        await oauth.login("demo@example.invalid", "demo-password")
    assert api.request.await_args.args[:2] == ("POST", f"{IDP}/identifier")
    assert "password" not in api.request.await_args.args[2]
    oauth._finalize_session.assert_not_awaited()

"""Custom exceptions for the Audi Connect client."""


class AudiConnectError(Exception):
    """Base exception for all Audi Connect errors."""


class AuthenticationError(AudiConnectError):
    """Raised when authentication fails (bad credentials, expired session, etc.)."""


class DeviceGrantRefused(AuthenticationError):
    """The issuer does not allow this client to use the device grant."""


class AssertionRejected(AuthenticationError):
    """The legacy authorization-code exchange rejected the app assertion."""


class VehicleListUnavailable(AuthenticationError):
    """Temporary upstream failure during vehicle list validation."""


class AccessTokenRejected(AuthenticationError):
    """The vehicle list requires a fresh access token."""


class TokenRefreshError(AudiConnectError):
    """Raised when token refresh fails."""


class RefreshTokenRejected(TokenRefreshError):
    """The issuer explicitly rejected a refresh grant."""


class VehicleNotFoundError(AudiConnectError):
    """Raised when the requested VIN is not found."""


class CommandResponseError(AudiConnectError):
    """A command received success headers but its result could not be read."""


class ActionFailedError(AudiConnectError):
    """Raised when a vehicle action (lock, climate, etc.) fails."""


class TemperaturePrecisionError(ActionFailedError):
    """The selected vehicle API cannot represent this temperature."""

    def __init__(self):
        super().__init__("Legacy climate control requires increments of 0.1 °C.")


class SpinRequiredError(AudiConnectError):
    """Raised when an action requires S-PIN but none was provided."""


class CountryNotSupportedError(AudiConnectError):
    """Raised when the configured country is not in Audi's market list."""


class RequestTimeoutError(AudiConnectError):
    """Raised when an API request times out."""

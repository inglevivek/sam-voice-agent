"""Expected failures. Each carries a stable code and a message safe to show a caller or staff member.

Never put caller details (names, numbers, transcript text) in a message: messages are logged and returned.
"""


class AppError(Exception):
    code = "internal_error"
    http_status = 500
    default_message = "Something went wrong."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class ValidationFailed(AppError):
    code = "validation_failed"
    http_status = 422
    default_message = "Some details were not valid."


class NotFound(AppError):
    code = "not_found"
    http_status = 404
    default_message = "Not found."


class Unauthorised(AppError):
    code = "unauthorised"
    http_status = 401
    default_message = "Sign-in required."


class IdempotencyConflict(AppError):
    code = "idempotency_conflict"
    http_status = 409
    default_message = "This request key was already used for different details."


class CapacityReached(AppError):
    code = "capacity_reached"
    http_status = 503
    default_message = "All lines are busy. Please try again shortly."


class ProviderError(AppError):
    """Base for model provider failures. Providers raise only these, never their client's errors."""

    code = "provider_error"
    http_status = 503
    default_message = "A speech or language service is unavailable."


class ProviderTimeout(ProviderError):
    code = "provider_timeout"
    default_message = "A speech or language service took too long."


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"


class InvalidModelOutput(ProviderError):
    code = "invalid_model_output"
    default_message = "The language model returned something unusable."


class StorageUnavailable(AppError):
    code = "storage_unavailable"
    http_status = 503
    default_message = "Storage is unavailable."

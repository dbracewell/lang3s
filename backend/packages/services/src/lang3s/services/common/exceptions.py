from pydantic import BaseModel

"""Domain-specific exception hierarchy for the Lang3s framework.

Defines base exceptions and HTTP status-coded subclasses that map directly
to standard REST API response error codes.
"""


class Lang3sException(Exception):
    """Base exception for all domain and runtime errors within Lang3s."""


class CodedException(Lang3sException):
    """Base class for exceptions carrying an HTTP status code for API translation.

    Attributes:
        code: The HTTP status code associated with this error (e.g., 400, 401, 404).
        message: Human-readable error description explaining the failure reason.
    """

    def __init__(self, code: int, message: str) -> None:
        """Initialize a coded exception with an HTTP status code and message.

        Args:
            code: Integer HTTP status code representing the error category.
            message: Informative error message for logging or API response bodies.
        """
        super().__init__(message)
        self.code = code
        self.reason = message  # Stable machine-readable reason for the error, if applicable.


class BadDataException(CodedException):
    """Exception raised when client request payload or ingested data is malformed (HTTP 400)."""

    def __init__(self, message: str = "Bad Data") -> None:
        """Initialize with an optional custom message defaulting to 'Bad Data'.

        Args:
            message: Detailed explanation of what part of the data was invalid.
        """
        super().__init__(400, message)


class UnauthorizedException(CodedException):
    """Exception raised when a request lacks valid authentication credentials (HTTP 401)."""

    def __init__(self, message: str = "Unauthorized") -> None:
        """Initialize with an optional custom message defaulting to 'Unauthorized'.

        Args:
            message: Explanation of the authentication failure.
        """
        super().__init__(401, message)


class NotFoundException(CodedException):
    """Exception raised when a requested resource does not exist or is inaccessible (HTTP 404)."""

    def __init__(self, message: str = "Resource not found") -> None:
        """Initialize with an optional custom message defaulting to 'Resource not found'.

        Args:
            message: Identifier or description of the missing resource.
        """
        super().__init__(404, message)


class ForbiddenException(CodedException):
    """Exception raised when the caller is authenticated but lacks required permissions (HTTP 403)."""

    def __init__(self, message: str = "Forbidden") -> None:
        """Initialize with an optional custom message defaulting to 'Forbidden'.

        Args:
            message: Reason why access to the action or resource was denied.
        """
        super().__init__(403, message)


class ConflictException(CodedException):
    """Exception raised when a request conflicts with the current state of a resource (HTTP 409)."""

    def __init__(self, message: str = "Conflict") -> None:
        """Initialize with an optional custom message defaulting to 'Conflict'.

        Args:
            message: Details regarding the state conflict (e.g., duplicate unique constraint).
        """
        super().__init__(409, message)


class PayloadTooLargeException(CodedException):
    """Exception raised when a request body exceeds the allowed size (HTTP 413)."""

    def __init__(self, message: str = "Payload Too Large") -> None:
        """Initialize with an optional custom message defaulting to 'Payload Too Large'.

        Args:
            message: Generic explanation safe to return to clients.
        """
        super().__init__(413, message)


class ErrorDetail(BaseModel):
    """Standard error response body: a message plus its HTTP status code.

    ``reason`` is a stable machine-readable cause for errors a client must tell
    apart (for example ``course_managed``); most errors omit it.
    """

    detail: str
    code: int
    reason: str | None = None


class TooManyRequestsException(CodedException):
    """Exception raised when a client exceeds the allowed request rate (HTTP 429)."""

    def __init__(self, message: str = "Too Many Requests") -> None:
        super().__init__(429, message)


class ServiceUnavailableException(CodedException):
    """Exception raised when the service is temporarily unable to handle a request (HTTP 503)."""

    def __init__(self, message: str = "Service temporarily unavailable") -> None:
        """Initialize with an optional custom message defaulting to 'Service temporarily unavailable'.

        Args:
            message: Generic explanation safe to return to clients.
        """
        super().__init__(503, message)


class UnprocessableEntityException(CodedException):
    """Exception raised when a well-formed request cannot be processed semantically (HTTP 422)."""

    def __init__(self, message: str = "Unprocessable Entity") -> None:
        super().__init__(422, message)

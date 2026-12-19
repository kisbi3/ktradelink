"""Read one bounded body before using any response data."""

from http.client import HTTPResponse


class BodyTooLarge(ValueError):
    """The library byte limit was exceeded."""


def read_bounded_body(response: HTTPResponse, limit: int) -> bytes:
    """Discard short bodies even if the received prefix is valid JSON."""
    body = response.read(limit + 1)
    if type(body) is not bytes:
        raise ValueError("invalid response body")
    if len(body) > limit:
        raise BodyTooLarge
    # HTTPResponse.read(amt) can return a short body on early EOF. The
    # remaining length is None for chunked and close-delimited messages.
    remaining = getattr(response, "length", None)
    if remaining is not None and (type(remaining) is not int or remaining != 0):
        raise ValueError("incomplete response body")
    return body

"""Read one bounded body before using any response data."""

from http.client import HTTPMessage, HTTPResponse


class BodyTooLarge(ValueError):
    """The library byte limit was exceeded."""


def _declared_length(response: HTTPResponse) -> int | None:
    """Require one unambiguous framing choice before accepting a JSON body."""
    headers = getattr(response, "headers", None)
    if isinstance(headers, HTTPMessage) and headers.defects:
        # A malformed line can make later fields invisible to the parser.
        raise ValueError("malformed response headers")
    length = None
    chunked = False
    for name, value in response.getheaders():
        field = name.lower()
        if field == "content-length":
            digits = value.strip(" \t")
            if length is not None or not digits.isascii() or not digits.isdecimal():
                raise ValueError("ambiguous response length")
            length = int(digits)
        elif field == "transfer-encoding":
            if chunked or value.strip(" \t").lower() != "chunked":
                raise ValueError("unsupported transfer coding")
            chunked = True
    if chunked and (length is not None or response.chunked is not True):
        raise ValueError("ambiguous transfer coding")
    return length


def read_bounded_body(response: HTTPResponse, limit: int) -> bytes:
    """Discard short bodies even if the received prefix is valid JSON."""
    length = _declared_length(response)
    if length is not None and length > limit:
        raise BodyTooLarge
    body = response.read(limit + 1)
    if type(body) is not bytes:
        raise ValueError("invalid response body")
    if len(body) > limit:
        raise BodyTooLarge
    if length is not None and len(body) != length:
        raise ValueError("response length mismatch")
    # HTTPResponse.read(amt) can return a short body on early EOF. The
    # remaining length is None for chunked and close-delimited messages.
    remaining = getattr(response, "length", None)
    if remaining is not None and (type(remaining) is not int or remaining != 0):
        raise ValueError("incomplete response body")
    return body

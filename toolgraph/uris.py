"""Resource-URI canonicalization, shared by the crawler, manifest, and queries.

MCP returns resource URIs as pydantic ``AnyUrl``, which normalizes (adds a
trailing slash to authority-only URLs, lowercases scheme/host, etc.). The
manifest is authored as raw strings. Both sides must canonicalize identically
or a governed resource and a crawled resource become two different graph nodes —
which would let a deny-governed resource slip past as ALLOW. Run every resource
URI through ``normalize_resource_uri`` at both write and read boundaries.
"""

from __future__ import annotations

import re
import unicodedata
import warnings

from pydantic import AnyUrl, ValidationError

from toolgraph.redaction import is_credential_shaped_identity


class ResourceUriNormalizationWarning(UserWarning):
    """A URL-shaped resource identifier could not be canonicalized."""


# A URI scheme (RFC 3986): scheme = ALPHA *( ALPHA / DIGIT / "+" / "-" / "." ) ":"
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
_TOOL_REF_PREFIX = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*::")


def normalize_resource_uri(uri: str) -> str:
    """Canonicalize a resource URI the same way MCP's AnyUrl does.

    Non-URL strings (custom identifiers AnyUrl can't parse) are returned
    unchanged, so they still match consistently across write and read.
    """
    try:
        return str(AnyUrl(uri))
    except (ValidationError, ValueError):
        if "://" in uri:
            # A string that *looks* like a URL but fails to parse is exactly
            # the identity-split hazard this module's docstring describes: if
            # the other boundary's pydantic parses it, a deny-governed
            # resource and its crawled twin become two different nodes. Custom
            # non-URL identifiers (no "://") fall through silently by design.
            warnings.warn(
                "resource URI could not be canonicalized and is used verbatim;"
                " if the crawler and manifest disagree about this URI, its"
                " governance may not attach",
                ResourceUriNormalizationWarning,
                stacklevel=2,
            )
        return uri


def canonical_for_lookup(value: str) -> str:
    """``normalize_resource_uri`` without its warning, for comparing and lookup.

    For strings that may not be resources at all (a tool ref checked for a
    collision, a ``blast_radius`` argument that may be a policy id): one that
    looks like a URL but fails to parse must not warn about a resource
    identity nobody is creating.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ResourceUriNormalizationWarning)
        return normalize_resource_uri(value)


def is_resource_ref(ref: str) -> bool:
    """Distinguish a resource URI from a tool ref / policy id.

    A resource URI carries a URI scheme (``scheme:`` — covers ``file:///x``,
    ``memory:foo``, ``urn:secret``, ``file:/tmp/a``), whereas a tool ref is the
    ``server::tool`` convention or a bare name. Only a leading ``server::``
    prefix suppresses URI detection; IPv6 URI authorities such as
    ``http://[::1]/x`` also contain ``::`` and must still be treated as
    resources.
    """
    if _TOOL_REF_PREFIX.match(ref):
        return False
    return bool(_SCHEME.match(ref))


_CONTAINMENT_FORBIDDEN = frozenset({"'", '"', "?", "#", "@"})


def containment_identity_error(uri: str) -> str | None:
    """Validate one containment endpoint under ADR-0018 Decision 2.

    Returns a short reason when ``uri`` is rejected, or ``None`` when valid.
    Failing URIs are rejected rather than rewritten so containment never hides
    normalization drift.
    """
    if not uri:
        return "must not be empty"
    for ch in uri:
        if ch.isspace() or unicodedata.category(ch).startswith("C"):
            return "must not contain whitespace or control characters"
        if ch in _CONTAINMENT_FORBIDDEN:
            return f"must not contain {ch!r}"
    if is_credential_shaped_identity(uri):
        return "must not contain credential-shaped data"
    if _SCHEME.match(uri) and not _TOOL_REF_PREFIX.match(uri):
        try:
            parsed = str(AnyUrl(uri))
        except (ValidationError, ValueError):
            return "scheme-bearing containment resource must parse as a valid URI"
        if parsed != uri:
            return "must already be normalized (fixed point of normalize_resource_uri)"
    elif canonical_for_lookup(uri) != uri:
        return "must already be normalized (fixed point of normalize_resource_uri)"
    return None

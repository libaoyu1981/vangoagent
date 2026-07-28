"""Build-time product-edition boundary.

The internal product tree builds the enterprise edition.  The community export
replaces only :mod:`app.edition.build` with the committed community build
descriptor; it never receives ``app.licensing`` or an enterprise trust root.
"""

from .runtime import (
    EDITION_NAME,
    EDITION_STATUS_PATH,
    EDITION_STATUS_COMPATIBILITY_PATHS,
    EDITION_REPAIR_PATHS,
    EditionDeniedError,
    EditionMiddleware,
    EditionService,
    EditionSkillActivationMiddleware,
    feature_for_http_request,
    watch_edition,
)

__all__ = [
    "EDITION_NAME",
    "EDITION_STATUS_PATH",
    "EDITION_STATUS_COMPATIBILITY_PATHS",
    "EDITION_REPAIR_PATHS",
    "EditionDeniedError",
    "EditionMiddleware",
    "EditionService",
    "EditionSkillActivationMiddleware",
    "feature_for_http_request",
    "watch_edition",
]

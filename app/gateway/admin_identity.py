"""P28 Admin/Identity service proof.

No FastAPI route is registered here. Admin/Identity remains proof-only until
upstream SSO/SCIM/step-up/KMS/WORM/legal hold/delete evidence and later gates
approve runtime exposure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.admin_identity import (
    BACKUP_SECRET_DISPLAY_ALLOWED,
    CREDENTIAL_SECRET_DISPLAY_ALLOWED,
    PRODUCTION_R4_ADMIN_ACTION_ALLOWED,
    TOKEN_DISPLAY_ALLOWED,
    CapabilityBundleAssignment,
    ImpersonationSession,
)


@dataclass(frozen=True)
class AdminIdentityProofService:
    assignment: CapabilityBundleAssignment
    impersonation: ImpersonationSession | None = None

    @property
    def token_display_allowed(self) -> bool:
        return TOKEN_DISPLAY_ALLOWED

    @property
    def credential_secret_display_allowed(self) -> bool:
        return CREDENTIAL_SECRET_DISPLAY_ALLOWED

    @property
    def backup_secret_display_allowed(self) -> bool:
        return BACKUP_SECRET_DISPLAY_ALLOWED

    @property
    def production_r4_admin_action_allowed(self) -> bool:
        return PRODUCTION_R4_ADMIN_ACTION_ALLOWED

    def public(self) -> dict[str, Any]:
        return {
            "assignment": self.assignment.public(),
            "impersonation": self.impersonation.public() if self.impersonation else None,
            "token never displayed": not self.token_display_allowed,
            "credential_secret_display_allowed": self.credential_secret_display_allowed,
            "backup_secret_display_allowed": self.backup_secret_display_allowed,
            "production_r4_admin_action_allowed": self.production_r4_admin_action_allowed,
        }


assert TOKEN_DISPLAY_ALLOWED is False
assert CREDENTIAL_SECRET_DISPLAY_ALLOWED is False
assert BACKUP_SECRET_DISPLAY_ALLOWED is False
assert PRODUCTION_R4_ADMIN_ACTION_ALLOWED is False

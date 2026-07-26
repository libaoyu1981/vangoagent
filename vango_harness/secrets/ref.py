from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class SecretRef:
    """A pointer to a secret, not the secret value itself."""

    scheme: str
    name: str
    tenant_id: str | None = None
    project: str | None = None

    @property
    def uri(self) -> str:
        if self.scheme == "env":
            return f"env://{self.name}"
        if self.tenant_id and self.project:
            return f"secret://{self.tenant_id}/{self.project}/{self.name}"
        return f"secret://{self.name}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SecretPreview:
    ref: str
    source: str
    present: bool
    preview: str

    def to_dict(self) -> dict:
        return asdict(self)


class SecretValue:
    """Resolved secret value with a deliberately redacted representation."""

    __slots__ = ("ref", "_value", "source")

    def __init__(self, ref: SecretRef, value: str, source: str):
        self.ref = ref
        self._value = value
        self.source = source

    @property
    def value(self) -> str:
        return self._value

    def preview(self) -> SecretPreview:
        return secret_preview(self.ref, self._value, self.source)

    def __str__(self) -> str:
        return self.preview().preview

    def __repr__(self) -> str:
        preview = self.preview()
        return (
            "SecretValue("
            f"ref={preview.ref!r}, source={preview.source!r}, "
            f"present={preview.present!r}, preview={preview.preview!r})"
        )


def parse_secret_ref(value: str) -> SecretRef | None:
    raw = (value or "").strip()
    if raw.startswith("env://"):
        parsed = urlparse(raw)
        name = (parsed.netloc + parsed.path).lstrip("/")
        return SecretRef(scheme="env", name=name) if name else None
    if not raw.startswith("secret://"):
        return None
    parsed = urlparse(raw)
    path = (parsed.netloc + parsed.path).strip("/")
    parts = [part for part in path.split("/") if part]
    if len(parts) >= 3:
        return SecretRef(scheme="secret", tenant_id=parts[0], project=parts[1], name="/".join(parts[2:]))
    if parts:
        return SecretRef(scheme="secret", name="/".join(parts))
    return None


def secret_preview(ref: SecretRef, value: str | None, source: str) -> SecretPreview:
    present = bool(value)
    digest = hashlib.sha256((value or "").encode("utf-8")).hexdigest()[:12] if present else "missing"
    length = len(value or "")
    return SecretPreview(
        ref=ref.uri,
        source=source,
        present=present,
        preview=f"<redacted:{digest}:len={length}>" if present else "<missing>",
    )

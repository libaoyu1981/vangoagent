from __future__ import annotations

from vango_harness.secrets import (
    EnvSecretBackend,
    SecretResolver,
    parse_secret_ref,
    redact_mapping,
    redact_text,
    resolve_config_value,
)


def test_secret_ref_resolves_env_and_never_prints_plain_value(monkeypatch):
    monkeypatch.setenv("GLM_API_KEY", "sk-live-secret-value")
    resolver = SecretResolver(EnvSecretBackend())

    ref = parse_secret_ref("env://GLM_API_KEY")
    assert ref is not None
    value = resolver.resolve_ref(ref)

    assert value.value == "sk-live-secret-value"
    assert "sk-live-secret-value" not in repr(value)
    assert "sk-live-secret-value" not in str(value)
    assert value.preview().to_dict()["present"] is True


def test_secret_ref_resolves_secret_uri_from_namespaced_env(monkeypatch):
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_GLM_API_KEY", "tenant-secret")
    resolver = SecretResolver(EnvSecretBackend())

    assert resolver.resolve_string("secret://tenant-a/biao/glm_api_key") == "tenant-secret"


def test_resolve_config_value_keeps_legacy_env_compatibility(monkeypatch):
    monkeypatch.setenv("GLM_API_KEY", "compat-secret")
    cfg = {
        "api_key": "env://GLM_API_KEY",
        "authorization": "Bearer ${GLM_API_KEY}",
        "nested": ["${GLM_API_KEY}"],
    }

    resolved = resolve_config_value(cfg, SecretResolver(EnvSecretBackend()))

    assert resolved["api_key"] == "compat-secret"
    assert resolved["authorization"] == "Bearer compat-secret"
    assert resolved["nested"] == ["compat-secret"]


def test_redaction_removes_secret_material_from_text_and_mapping():
    secret = "plain-secret"
    payload = {
        "api_key": secret,
        "headers": {"Authorization": f"Bearer {secret}"},
        "safe": f"value {secret}",
    }

    redacted = redact_mapping(payload, [secret])
    rendered = str(redacted)

    assert secret not in rendered
    assert redacted["api_key"] == "<redacted>"
    assert redacted["headers"]["Authorization"] == "<redacted>"
    assert redact_text(f"token={secret}", [secret]) == "token=<redacted>"

from vango_harness.messages import Message, Role
from vango_harness.models.base import ModelRequest
from vango_harness.models.openai_compat import OpenAICompatModel
from vango_harness.models.yudao_registry import build_yudao_model_configs


def test_builds_enabled_chat_model_from_yudao_rows():
    models = [
        {
            "id": 101,
            "keyId": 201,
            "name": "GLM",
            "model": "glm-4",
            "platform": "ZhiPu",
            "type": 1,
            "status": 0,
            "sort": 1,
            "temperature": 0.5,
            "maxTokens": 2048,
        }
    ]
    keys = [{"id": 201, "apiKey": "secret-value", "platform": "ZhiPu", "status": 0, "url": ""}]

    chat, embeddings, status = build_yudao_model_configs(models, keys)

    assert embeddings == []
    assert chat == [
        {
            "name": "glm-4",
            "use": "vango_harness.models.openai_compat:OpenAICompatModel",
            "base_url": "https://open.bigmodel.cn/api/paas/v4",
            "model": "glm-4",
            "api_key": "secret-value",
            "source": "yudao",
            "yudao_model_id": 101,
            "yudao_api_key_id": 201,
            "platform": "ZhiPu",
            "temperature": 0.5,
            "max_tokens": 2048,
        }
    ]
    assert status.loaded_models == 1
    assert "secret-value" not in str(status.as_dict())


def test_skips_unsupported_platform_and_disabled_key():
    models = [
        {"id": 1, "keyId": 11, "model": "x", "platform": "UnknownAI", "type": 1, "status": 0},
        {"id": 2, "keyId": 12, "model": "y", "platform": "ZhiPu", "type": 1, "status": 0},
    ]
    keys = [
        {"id": 11, "apiKey": "secret-a", "platform": "UnknownAI", "status": 0, "url": "https://x"},
        {"id": 12, "apiKey": "secret-b", "platform": "ZhiPu", "status": 1, "url": ""},
    ]

    chat, embeddings, status = build_yudao_model_configs(models, keys)

    assert chat == []
    assert embeddings == []
    assert status.skipped == {"unsupported_platform:UnknownAI": 1, "api_key_disabled": 1}
    assert "secret-a" not in str(status.as_dict())
    assert "secret-b" not in str(status.as_dict())


def test_duplicate_yudao_model_names_get_stable_suffix():
    models = [
        {"id": 1, "keyId": 11, "model": "same", "platform": "ZhiPu", "type": 1, "status": 0},
        {"id": 2, "keyId": 11, "model": "same", "platform": "ZhiPu", "type": 1, "status": 0},
    ]
    keys = [{"id": 11, "apiKey": "secret", "platform": "ZhiPu", "status": 0, "url": ""}]

    chat, _, _ = build_yudao_model_configs(models, keys)

    assert [row["name"] for row in chat] == ["same", "same#2"]


def test_openai_compat_payload_uses_provider_model_not_request_alias():
    model = OpenAICompatModel(
        name="registry-alias",
        base_url="https://example.com/v1",
        model="real-upstream-model",
        api_key="secret",
    )
    req = ModelRequest(messages=[Message(role=Role.USER, content="hi")], model="registry-alias")

    payload = model._payload(req, stream=False)

    assert payload["model"] == "real-upstream-model"


def test_openai_compat_stream_usage_option_is_opt_in():
    req = ModelRequest(messages=[Message(role=Role.USER, content="hi")], model="registry-alias")

    default_model = OpenAICompatModel(
        name="registry-alias",
        base_url="https://example.com/v1",
        model="real-upstream-model",
        api_key="secret",
    )
    usage_model = OpenAICompatModel(
        name="registry-alias",
        base_url="https://example.com/v1",
        model="real-upstream-model",
        api_key="secret",
        stream_include_usage=True,
    )

    assert "stream_options" not in default_model._payload(req, stream=True)
    assert usage_model._payload(req, stream=True)["stream_options"] == {"include_usage": True}

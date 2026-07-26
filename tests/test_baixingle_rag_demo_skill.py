from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
SKILL_PATH = ROOT / "skills" / "baixingle-rag-demo" / "SKILL.md"


def _skill_text() -> str:
    return SKILL_PATH.read_text(encoding="utf-8")


def test_baixingle_rag_demo_is_the_default_without_rebranding():
    for path in (ROOT / "config.yaml", ROOT / "deploy" / "production" / "config.production.yaml"):
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert config["baixingle"]["default_skill"] == "baixingle-rag-demo"
        assert "百姓乐" in config["agent_profiles"]["baixingle"]["name"]
        assert "陕旅" not in config["agent_profiles"]["baixingle"]["name"]


def test_baixingle_rag_demo_enforces_evidence_citations_and_safe_refusal():
    text = _skill_text()
    required = (
        "RAG evidence",
        "source_id",
        "资料来源",
        "当前知识库没有足够依据",
        "不以模型常识补写企业规定",
        "脱敏演示数据",
        "可信 SSO 身份",
        "多文档综合",
        "正式执行以客户发布文件为准",
    )
    assert all(marker in text for marker in required)


def test_baixingle_rag_demo_manifest_stays_readonly_and_project_scoped():
    text = _skill_text()
    _opening, frontmatter, _body = text.split("---", 2)
    manifest = yaml.safe_load(frontmatter)
    assert manifest["project"] == "baixingle"
    assert manifest["scope"] == "project"
    assert manifest["risk_level"] == "low"
    assert manifest["security"]["sandbox_profile"] == "read_only"
    assert manifest["security"]["network_access"] == "none"
    assert manifest["permission_codes"] == ["agent:baixingle:skill:run"]

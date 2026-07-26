from pathlib import Path

from vango_harness.context import Identity, RunContext
from vango_harness.skills.manifest import parse_skill_manifest
from vango_harness.skills.registry import visible_skills
from vango_harness.skills.store import SkillStore


def _write_skill(root: Path, name: str, body: str, frontmatter: str) -> Path:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"---\n{frontmatter}\n---\n\n{body}", encoding="utf-8")
    return path


def test_v1_skill_normalizes_without_default_body_limit(tmp_path):
    body = "x" * 13000
    path = _write_skill(
        tmp_path,
        "biao-assistant",
        body,
        "name: biao-assistant\ndescription: Biao assistant\nallowed-tools: [notice_search]\n",
    )

    manifest = parse_skill_manifest(path.read_text(encoding="utf-8"), path=str(path.parent), root=str(tmp_path))

    assert manifest.schema_version == 1
    assert manifest.disabled_reason is None
    assert manifest.context_policy.max_body_chars is None
    assert manifest.project == "biao"
    assert manifest.package == "builtin-biao"


def test_official_frontmatter_reads_metadata_vango_and_allowed_tools_string(tmp_path):
    path = _write_skill(
        tmp_path,
        "biao-official",
        "body",
        "\n".join([
            "name: biao-official",
            "description: Use this skill when the user asks for bidding notice reports.",
            "license: Vango-internal",
            "compatibility: Requires biao project context.",
            'allowed-tools: "notice_report notice_stats"',
            "metadata:",
            "  vango:",
            "    display_name: 标讯报告",
            "    project: biao",
            "    agent_name: 标讯快手",
            '    version: "1.01"',
            "    category: project",
            "    risk_level: low",
            "    data_domains:",
            "      - biao.notices",
            "    permission_codes:",
            "      - agent:biao:notice:report",
        ]),
    )

    manifest = parse_skill_manifest(path.read_text(encoding="utf-8"), path=str(path.parent), root=str(tmp_path))

    assert manifest.disabled_reason is None
    assert manifest.allowed_tools == ("notice_report", "notice_stats")
    assert manifest.display_name == "标讯报告"
    assert manifest.project == "biao"
    assert manifest.version == "1.01"
    assert manifest.risk_level == "low"
    assert manifest.compatibility == "Requires biao project context."
    assert manifest.metadata["vango"]["agent_name"] == "标讯快手"
    assert manifest.data_domains == ("biao.notices",)
    assert manifest.permission_codes == ("agent:biao:notice:report",)


def test_v2_skill_enforces_explicit_body_limit(tmp_path):
    path = _write_skill(
        tmp_path,
        "biao-limited",
        "too long",
        "\n".join([
            "schema_version: 2",
            "name: biao-limited",
            "description: Limited skill",
            "version: 1.0.0",
            "project: biao",
            "context_policy:",
            "  max_body_chars: 3",
        ]),
    )

    manifest = parse_skill_manifest(path.read_text(encoding="utf-8"), path=str(path.parent), root=str(tmp_path))

    assert manifest.disabled_reason == "validation_error"
    assert "body exceeds context_policy.max_body_chars" in manifest.validation_errors


def test_invalid_asset_path_disables_skill(tmp_path):
    path = _write_skill(
        tmp_path,
        "biao-asset",
        "body",
        "\n".join([
            "schema_version: 2",
            "name: biao-asset",
            "description: Asset skill",
            "version: 1.0.0",
            "project: biao",
            "assets:",
            "  - path: ../secret.txt",
        ]),
    )

    manifest = parse_skill_manifest(path.read_text(encoding="utf-8"), path=str(path.parent), root=str(tmp_path))

    assert manifest.disabled_reason == "validation_error"
    assert any("escapes" in err for err in manifest.validation_errors)


def test_store_records_bad_skill_for_admin_catalog(tmp_path):
    _write_skill(
        tmp_path,
        "bad-skill",
        "body",
        "name: Bad Skill\ndescription: Broken\nallowed-tools: nope\n",
    )

    store = SkillStore([str(tmp_path)]).discover()

    assert store.names() == []
    rows = store.admin_skill_dicts()
    assert rows[0]["disabled_reason"] == "validation_error"
    assert rows[0]["validation_errors"]


def test_repo_project_skills_are_official_metadata_compatible():
    root = Path(__file__).resolve().parents[1]
    store = SkillStore([str(root / "skills")]).discover()
    rows = {row["path"]: row for row in store.admin_skill_dicts()}

    expected = {
        "yanchang-assistant": ("yanchang", "1.01"),
        "jianyan-analysis": ("jianyan", "1.03"),
        "baixingle-assistant": ("baixingle", "1.0.0"),
        "baixingle-rag-demo": ("baixingle", "1.0.0"),
        "biao-assistant": ("biao", "1.01"),
        "biao-brief": ("biao", "1.01"),
        "custom/biao-brief": ("biao", "1.01"),
    }
    assert expected.keys() <= rows.keys()
    for path, (project, version) in expected.items():
        row = rows[path]
        assert row["validation_errors"] == []
        assert row["project"] == project
        assert row["version"] == version
        assert row["metadata"]["vango"]["project"] == project
        assert row["metadata"]["vango"]["version"] == version
        assert isinstance(row["allowed_tools"], list)
        assert row["permission_codes"]
        assert row["data_domains"]
    assert rows["custom/biao-brief"]["override_of"] == "biao-brief"


def test_repo_project_skills_are_visible_with_project_permissions():
    root = Path(__file__).resolve().parents[1]
    store = SkillStore([str(root / "skills")]).discover()
    cases = {
        "biao": (
            [
                "agent:biao:notice:search",
                "agent:biao:notice:stats",
                "agent:biao:notice:report",
                "agent:biao:notice:budget",
            ],
            {"biao-assistant", "biao-brief"},
        ),
        "yanchang": (
            [
                "agent:yanchang:weighbill:read",
                "agent:yanchang:plan:read",
                "agent:yanchang:plan:write",
            ],
            {"yanchang-assistant"},
        ),
        "jianyan": (
            ["agent:jianyan:analysis:run"],
            {
                "jianyan-analysis",
                "jianyan-analyst",
                "jianyan-quality",
                "jianyan-price",
                "jianyan-reconcile",
            },
        ),
        "baixingle": (
            ["agent:baixingle:skill:run"],
            {
                "baixingle-assistant",
                "baixingle-rag-demo",
                "kh-expiry-assessment",
                "jichuxinxi",
                "mt-platform-report",
                "near-expiry-policy",
                "ps-delivery-report",
                "price-increase-analysis",
                "yb-medical-policy",
                "zl-warning-task",
            },
        ),
    }

    for project, (permissions, expected_names) in cases.items():
        ctx = RunContext(
            run_id="test",
            thread_id="test",
            project=project,
            identity=Identity(user_id="tester", permissions=permissions),
        )
        ctx.state["allowed_tools"] = [
            "notice_search",
            "notice_stats",
            "notice_report",
            "notice_budget",
            "yc_weigh_stats",
            "yc_plan_stats",
            "yc_record_plan",
            "run_skill_script",
            "task",
        ]
        assert {skill.name for skill in visible_skills(ctx, store)} == expected_names

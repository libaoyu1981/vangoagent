from pathlib import Path

from scripts.check_markdown_links import ROOT, check_files, discover_tracked_markdown


NEW_GOVERNANCE_DOCS = (
    ROOT / "README.md",
    ROOT / "docs" / "README.md",
    ROOT / "docs" / "audits" / "documentation-audit-2026-07-19.md",
    ROOT / "docs" / "standards" / "documentation-governance.md",
    ROOT / "docs" / "status" / "current-state.md",
)


def test_tracked_markdown_local_targets_exist() -> None:
    assert check_files(discover_tracked_markdown()) == []


def test_all_tracked_markdown_local_targets_exist() -> None:
    assert check_files(discover_tracked_markdown(include_upstream=True)) == []


def test_generated_community_readme_template_is_not_checked_as_repo_markdown() -> None:
    template = ROOT / "tools" / "community_release" / "templates" / "README.md"

    assert template.is_file()
    assert template not in discover_tracked_markdown(include_upstream=True)


def test_new_governance_documents_have_no_broken_local_targets() -> None:
    assert all(path.is_file() for path in NEW_GOVERNANCE_DOCS)
    assert check_files(list(NEW_GOVERNANCE_DOCS)) == []


def test_checker_reports_a_missing_local_target(tmp_path: Path) -> None:
    source = tmp_path / "sample.md"
    source.write_text("[missing](not-there.md)\n", encoding="utf-8")

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].target == "not-there.md"


def test_nested_project_root_relative_link_resolves_inside_project(
    tmp_path: Path,
) -> None:
    source = tmp_path / "web" / "README.md"
    target = tmp_path / "web" / ".gitee" / "ISSUE_TEMPLATE.md"
    source.parent.mkdir(parents=True)
    target.parent.mkdir(parents=True)
    source.write_text("[issue](/.gitee/ISSUE_TEMPLATE.md)\n", encoding="utf-8")
    target.write_text("# Issue\n", encoding="utf-8")

    assert check_files([source], root=tmp_path) == []


def test_vitepress_root_relative_asset_resolves_from_public_directory(
    tmp_path: Path,
) -> None:
    source = tmp_path / "web" / "docs" / "src" / "guide" / "page.md"
    target = tmp_path / "web" / "docs" / "src" / "public" / "guide" / "report.png"
    source.parent.mkdir(parents=True)
    target.parent.mkdir(parents=True)
    source.write_text("![report](/guide/report.png)\n", encoding="utf-8")
    target.write_bytes(b"png")

    assert check_files([source], root=tmp_path) == []


def test_yudao_root_relative_asset_resolves_from_nested_project(tmp_path: Path) -> None:
    source = tmp_path / "yudao" / "ruoyi-vue-pro" / "README.md"
    target = tmp_path / "yudao" / "ruoyi-vue-pro" / ".image" / "logo.png"
    source.parent.mkdir(parents=True)
    target.parent.mkdir(parents=True)
    source.write_text("![logo](/.image/logo.png)\n", encoding="utf-8")
    target.write_bytes(b"png")

    assert check_files([source], root=tmp_path) == []


def test_vitepress_public_prefix_is_not_silently_rewritten(tmp_path: Path) -> None:
    source = tmp_path / "web" / "docs" / "src" / "guide" / "page.md"
    actual = tmp_path / "web" / "docs" / "src" / "public" / "guide" / "locale.png"
    source.parent.mkdir(parents=True)
    actual.parent.mkdir(parents=True)
    source.write_text("![locale](/public/guide/locale.png)\n", encoding="utf-8")
    actual.write_bytes(b"png")

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].target == "/public/guide/locale.png"


def test_front_matter_relationship_target_is_checked(tmp_path: Path) -> None:
    source = tmp_path / "record.md"
    source.write_text(
        "---\nrelated:\n  - missing.md\n---\n\n# Record\n", encoding="utf-8"
    )

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].target == "missing.md"


def test_front_matter_flow_relationship_targets_are_checked(tmp_path: Path) -> None:
    source = tmp_path / "record.md"
    existing = tmp_path / "existing.md"
    source.write_text(
        "---\nrelated: [existing.md, missing.md]\n---\n\n# Record\n",
        encoding="utf-8",
    )
    existing.write_text("# Existing\n", encoding="utf-8")

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].target == "missing.md"


def test_reference_style_link_definition_is_checked(tmp_path: Path) -> None:
    source = tmp_path / "record.md"
    source.write_text(
        "Read the [guide][local].\n\n[local]: missing.md\n", encoding="utf-8"
    )

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].target == "missing.md"


def test_checker_rejects_existing_target_outside_repository(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "record.md"
    outside = tmp_path / "outside.md"
    source.write_text("[outside](../outside.md)\n", encoding="utf-8")
    outside.write_text("# Outside\n", encoding="utf-8")

    failures = check_files([source], root=root)

    assert len(failures) == 1
    assert failures[0].reason == "local target escapes repository"


def test_checker_rejects_unmanaged_existing_target(tmp_path: Path) -> None:
    source = tmp_path / "record.md"
    target = tmp_path / "unmanaged.md"
    source.write_text("[target](unmanaged.md)\n", encoding="utf-8")
    target.write_text("# Unmanaged\n", encoding="utf-8")

    failures = check_files([source], root=tmp_path, allowed_targets={source})

    assert len(failures) == 1
    assert failures[0].reason == "ignored or unmanaged local target"


def test_checker_rejects_file_uri(tmp_path: Path) -> None:
    source = tmp_path / "record.md"
    target = tmp_path / "target.md"
    source.write_text(f"[target]({target.as_uri()})\n", encoding="utf-8")
    target.write_text("# Target\n", encoding="utf-8")

    failures = check_files([source], root=tmp_path)

    assert len(failures) == 1
    assert failures[0].reason == "non-portable absolute/file URI target"

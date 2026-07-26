"""P14 migration CLI proof.

This tool is dry-run by default.  production --apply, cutover, primary switch,
real dual-write and external effect replay are intentionally rejected unless a
future Gate replaces this fixture/test-only contract.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.persistence.control_object_migration import (
    ControlObjectSnapshot,
    MigrationFamily,
    MigrationMode,
    MigrationPlan,
    MigrationTool as ContractMigrationTool,
)


class MigrationToolCliError(RuntimeError):
    pass


class MigrationToolCli:
    """Command wrapper kept separate from gateway/main.py."""

    def run(self, argv: list[str] | None = None) -> int:
        parser = argparse.ArgumentParser(description="P14 control-object migration dry-run proof")
        parser.add_argument(
            "family",
            choices=[item.value for item in MigrationFamily],
            help="object family to preview",
        )
        parser.add_argument("--dry-run", action="store_true", default=True, help="metadata-only dry-run by default")
        parser.add_argument("--apply", action="store_true", help="fixture/test apply only; production --apply is rejected")
        parser.add_argument("--fixture-test", action="store_true", help="allow fixture/test apply proof")
        parser.add_argument("--cutover", action="store_true", help="always rejected in P14-R0")
        parser.add_argument("--dual-write", action="store_true", help="always rejected in P14-R0")
        parser.add_argument("--json", action="store_true", help="emit JSON")
        args = parser.parse_args(argv)
        if args.cutover or args.dual_write:
            raise MigrationToolCliError("P14-R0 does not authorize cutover, primary switch or real dual-write")
        if args.apply and not args.fixture_test:
            raise MigrationToolCliError("P14-R0 rejects production --apply; use --fixture-test only in isolated tests")
        family = MigrationFamily(args.family)
        plan = MigrationPlan(
            family=family,
            source_contract_version="legacy-fixture",
            target_contract_version="p14-fixture",
            owner="libaoyu",
            max_dual_write_window="fixture-only",
            auto_stop_threshold=0,
        )
        tool = ContractMigrationTool(plan)
        sample = ControlObjectSnapshot(
            family=family,
            legacy_id=f"{family.value}-legacy-1",
            tenant_id="tenant-fixture",
            project_id="project-fixture",
            resource_type=family.value,
            resource_id=f"{family.value}-resource-1",
            version="1",
            status="import_preview",
            digest="fixture-digest",
            metadata={"source": "fixture", "content_included": False},
            classification="internal",
            residency="fixture",
        )
        report = tool.preview(
            [sample],
            approved_id_map={sample.legacy_id: f"{family.value}-canonical-1"},
            mode=MigrationMode.FIXTURE_APPLY if args.apply else MigrationMode.DRY_RUN,
            allow_fixture_apply=args.fixture_test,
        )
        payload = report.public()
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(json.dumps({"family": payload["family"], "counts": payload["counts"], "write_performed": payload["write_performed"]}, ensure_ascii=False, sort_keys=True))
        return 0


# Backward-compatible symbol expected by the P14 gate.
MigrationTool = MigrationToolCli


def main() -> int:
    try:
        return MigrationToolCli().run()
    except MigrationToolCliError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

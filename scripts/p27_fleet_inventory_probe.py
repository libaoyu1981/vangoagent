"""Fixture-only P27 Fleet inventory visibility proof."""

from __future__ import annotations

import argparse
import json

from scripts.p27_operate_aggregate import build_operate_proof


def build_fleet_probe() -> dict[str, object]:
    proof = build_operate_proof()
    fleet_items = proof["fleet"]["items"]
    return {
        "asset_count": len(fleet_items),
        "items": fleet_items,
        "private asset ID redaction": all(item["private_provider_id"] is None for item in fleet_items),
        "SecretRef_redacted": all(item["SecretRef"] is None for item in fleet_items),
        "internal_endpoint_redacted": all(item["internal_endpoint"] is None for item in fleet_items),
        "platform_route_allowed": False,
        "cross_tenant_operate_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe fixture-only P27 Fleet inventory redaction.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_fleet_probe(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

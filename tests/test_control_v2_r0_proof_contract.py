from pathlib import Path

import pytest

import scripts.audit_p23_alert_incident as p23
import scripts.audit_p24_evaluation_models as p24
import scripts.audit_p25_release_traffic as p25
import scripts.audit_p26_canary_effect_recovery as p26
import scripts.audit_p27_operate_fleet_cost as p27
import scripts.audit_p28_admin_compliance_audit as p28
import scripts.audit_p29_resilience_ha_dr as p29
import scripts.audit_p30_enterprise_rollout as p30


@pytest.mark.parametrize(
    "paths",
    (
        p23.P23_REQUIRED_PROOF_FILES,
        p24.P24_REQUIRED_PROOF_FILES,
        p25.P25_REQUIRED_PROOF_FILES,
        p26.P26_REQUIRED_PROOF_FILES,
        p27.P27_REQUIRED_PROOF_FILES,
        p28.P28_REQUIRED_PROOF_FILES,
        p29.P29_REQUIRED_PROOF_FILES,
        p30.P30_REQUIRED_PROOF_FILES,
    ),
)
def test_each_r0_batch_view_uses_shared_fail_closed_component(
    paths: tuple[Path, ...],
) -> None:
    assert p23.audit_r0_vue_proof_files(paths) == []


def test_r0_view_rejects_component_substitution(tmp_path: Path) -> None:
    view = tmp_path / "BrokenView.vue"
    view.write_text(
        """<script setup lang="ts">
import AsyncState from './AsyncState.vue';
const dataBlocks = [];
const closedActions = [];
</script>
<template><AsyncState :data-blocks="dataBlocks" :closed-actions="closedActions" /></template>
""",
        encoding="utf-8",
    )

    errors = p23.audit_r0_vue_proof_files((view,))

    assert any("missing shared R0 proof binding" in error for error in errors)


def test_r0_view_rejects_unbound_closed_actions(tmp_path: Path) -> None:
    view = tmp_path / "UnboundActionsView.vue"
    view.write_text(
        """<script setup lang="ts">
import R0ProofView from './R0ProofView.vue';
const dataBlocks = [];
const closedActions = [];
</script>
<template><R0ProofView :data-blocks="dataBlocks" /></template>
""",
        encoding="utf-8",
    )

    errors = p23.audit_r0_vue_proof_files((view,))

    assert any("declares closedActions but does not bind" in error for error in errors)


def test_shared_r0_component_must_render_capabilities_as_unsupported(
    tmp_path: Path,
) -> None:
    component = tmp_path / "R0ProofView.vue"
    component.write_text(
        '<template><CapabilityGate v-for="action in closedActions" state="supported" /></template>\n',
        encoding="utf-8",
    )

    errors = p23.audit_r0_shared_component(component)

    assert any("missing fail-closed terms" in error for error in errors)

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CUTOVER = ROOT / "scripts" / "deploy" / "ops" / "cutover.sh"
NGINX = ROOT / "deploy" / "production" / "nginx" / "vangoagent.conf"


def _server_blocks(config: str) -> list[str]:
    blocks: list[str] = []
    offset = 0
    while True:
        start = config.find("server {", offset)
        if start < 0:
            return blocks
        depth = 0
        end = start
        for end in range(start, len(config)):
            if config[end] == "{":
                depth += 1
            elif config[end] == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(config[start : end + 1])
                    offset = end + 1
                    break
        else:
            raise AssertionError("unterminated Nginx server block")


def test_cutover_is_first_release_only_and_dry_run_by_default() -> None:
    script = CUTOVER.read_text(encoding="utf-8")

    assert 'execute="false"' in script
    assert 'readonly base_dir="/opt/vangoagent"' in script
    assert "--base-dir" not in script
    assert '[[ ! -e "$current_link" && ! -L "$current_link" ]]' in script
    assert '[[ -n "$approval_file" ]] || die "--execute requires --approval-file"' in script
    assert '[[ "$(stat -c \'%a\' -- "$path")" == "600" ]]' in script
    assert '[[ "$(stat -c \'%U\' -- "$path")" == "root" ]]' in script


def test_cutover_binds_release_restore_ingress_and_risk_evidence() -> None:
    script = CUTOVER.read_text(encoding="utf-8")

    required_approval_bindings = {
        "CUTOVER_APPROVED",
        "PUBLIC_REOPEN_APPROVED",
        "CUTOVER_ID",
        "EXACT_SHA",
        "DOMAIN",
        "EXPECTED_IP",
        "RELEASE_MANIFEST_SHA256",
        "BASELINE_MANIFEST_SHA256",
        "RESTORE_COMPLETION_SHA256",
        "RESTORE_REPORT_SHA256",
        "DATA_SCAN_WAIVER_SHA256",
        "SECURITY_GROUP_EVIDENCE_SHA256",
        "DNS_TLS_EVIDENCE_SHA256",
        "OFFSITE_BACKUP_EXCEPTION_SHA256",
        "REVIEWED_NGINX_CONFIG_SHA256",
    }
    for key in required_approval_bindings:
        assert f'require_marker "$approval_file" {key} ' in script

    assert "SOURCE_KIND local-test-baseline" in script
    assert "HISTORICAL_AUDIT ARCHIVED_NOT_ACTIVE" in script
    assert "SCAN_STATUS must be pass or waived_by_data_owner" in script
    assert "DATA_SCAN_WAIVER_APPROVED true" in script
    assert "DATABASES biaonew,yanchang,jianyan" in script
    assert "OFFSITE_BACKUP_EXCEPTION_APPROVED true" in script
    assert "APPROVED_RISK_EXCEPTION_NOT_PASS" in script
    assert "PUBLIC_PORTS 80,443,8080" in script
    assert "PUBLIC_INGRESS_UNBLOCKED true" in script


def test_cutover_has_fixed_order_atomic_link_and_fail_closed_cleanup() -> None:
    script = CUTOVER.read_text(encoding="utf-8")

    assert "readonly -a data_services=(" in script
    assert "readonly -a app_services=(yudao-server ragflow agent)" in script
    assert "--app-services" not in script
    assert "--data-services" not in script
    assert 'ln -s -- "$release_dir" "$temporary_link"' in script
    assert 'mv -Tf -- "$temporary_link" "$current_link"' in script
    assert 'up -d --no-deps "$service"' in script
    assert "cutover_failed()" in script
    assert "unlink_exact_release_link_for_retry()" in script
    assert '[[ ! -L "$link_path" ]]' in script
    assert '"$resolved" != "$expected"' in script
    assert 'unlink -- "$link_path"' in script
    assert "RETAINED_MAINTENANCE_NOT_CONFIRMED" in script
    assert "RETAINED_TARGET_MISMATCH" in script
    assert "REMOVED_EXACT_RELEASE_SAFE_TO_RETRY" in script
    assert 'current_cleanup_result="$(unlink_exact_release_link_for_retry' in script
    assert 'mktemp -d "${evidence_dir%/}/cutover-${cutover_id}-attempt-' in script
    assert 'cutover evidence directory already exists' not in script
    assert "immutable_release_deleted: `false`" in script
    assert "FAILED_MAINTENANCE_REMAINS_ENABLED" in script
    assert "data_services_stopped_or_deleted: `false`" in script
    assert "volumes_deleted: `false`" in script
    assert "docker compose" in script
    assert " down " not in script
    assert "down -v" not in script

    retry_helper = script[
        script.index("unlink_exact_release_link_for_retry()") : script.index(
            "\nrequire_linux\n"
        )
    ]
    maintenance_guard = retry_helper.index('if ! is_true "$maintenance_confirmed"')
    symlink_guard = retry_helper.index('if [[ ! -L "$link_path" ]]')
    exact_target_guard = retry_helper.index('"$resolved" != "$expected"')
    atomic_unlink = retry_helper.index('unlink -- "$link_path"')
    assert maintenance_guard < symlink_guard < exact_target_guard < atomic_unlink

    failure_handler = script[script.index("cutover_failed()") : script.index("trap cutover_failed EXIT")]
    maintenance_confirmation = failure_handler.index('maintenance_confirmed="true"')
    current_unlink_attempt = failure_handler.index(
        'current_cleanup_result="$(unlink_exact_release_link_for_retry'
    )
    app_stop = failure_handler.index("docker compose")
    assert maintenance_confirmation < current_unlink_attempt < app_stop
    assert 'finalize_evidence_sums "$cutover_evidence" 2>/dev/null || true' in failure_handler

    finalizer = script[
        script.index("finalize_evidence_sums()") : script.index(
            "\nunlink_exact_release_link_for_retry()"
        )
    ]
    assert "|| true" not in finalizer
    success_finalization = script[script.index('stage="evidence-finalization"') :]
    assert 'finalize_evidence_sums "$cutover_evidence"' in success_finalization
    assert 'finalize_evidence_sums "$cutover_evidence" 2>/dev/null || true' not in success_finalization

    internal = script.index('stage="internal-post-restore-verification"')
    reopen = script.index('rm -f -- "$maintenance_marker"')
    public = script.index('stage="public-post-restore-verification"')
    assert internal < reopen < public


def test_cutover_uses_type_isolated_local_baseline_verification() -> None:
    cutover = CUTOVER.read_text(encoding="utf-8")
    release_verifier = (ROOT / "scripts" / "deploy" / "ops" / "verify-release.sh").read_text(
        encoding="utf-8"
    )
    demo_guard = (ROOT / "scripts" / "deploy" / "ops" / "baseline-guard.sh").read_text(
        encoding="utf-8"
    )

    assert 'bash "${SCRIPT_DIR}/verify-local-test-baseline.sh"' in cutover
    assert "--baseline-mode local-test" in cutover
    assert 'baseline_mode="demo"' in release_verifier
    assert 'if [[ "$baseline_mode" == "demo" ]]' in release_verifier
    assert 'bash "${SCRIPT_DIR}/baseline-guard.sh"' in release_verifier
    assert 'bash "${SCRIPT_DIR}/verify-local-test-baseline.sh"' in release_verifier
    assert "only accepts package_type=demo" in demo_guard
    assert "local-test" not in demo_guard


def test_nginx_enforces_canonical_tls_entrypoint_and_unknown_host_rejection() -> None:
    config = NGINX.read_text(encoding="utf-8")
    blocks = _server_blocks(config)

    default_http = next(block for block in blocks if "listen 80 default_server;" in block)
    exact_http = next(
        block for block in blocks if "server_name vangoagent.com www.vangoagent.com;" in block
    )
    default_tls = next(block for block in blocks if "listen 443 ssl default_server;" in block)
    www_tls = next(block for block in blocks if "server_name www.vangoagent.com;" in block)
    apex_tls = next(block for block in blocks if "server_name vangoagent.com;" in block)

    assert "return 444;" in default_http
    assert "location ^~ /.well-known/acme-challenge/" in exact_http
    assert "try_files $uri =404;" in exact_http
    assert "return 308 https://vangoagent.com$request_uri;" in exact_http
    assert "ssl_reject_handshake on;" in default_tls
    assert "return 444;" in default_tls
    assert "return 308 https://vangoagent.com$request_uri;" in www_tls
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in www_tls
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in apex_tls
    assert 'Strict-Transport-Security "max-age=31536000" always;' in apex_tls
    assert "if (-f /opt/vangoagent/shared/maintenance/enabled)" in apex_tls
    assert "proxy_pass http://127.0.0.1:18000;" in apex_tls
    assert "proxy_pass http://127.0.0.1:14881;" in apex_tls
    assert apex_tls.index("location ~ /\\.") < apex_tls.index("location ~* \\.")

    stable_fullchain = "ssl_certificate /etc/nginx/vangoagent-tls/fullchain.pem;"
    stable_private_key = "ssl_certificate_key /etc/nginx/vangoagent-tls/privkey.pem;"
    assert config.count(stable_fullchain) == 2
    assert config.count(stable_private_key) == 2
    assert "/etc/letsencrypt/live/" not in config

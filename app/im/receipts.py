from __future__ import annotations

from app.im.models import ImDeliveryResult


def record_delivery_result(
    store,
    *,
    tenant_id: str,
    channel_id: str,
    result: ImDeliveryResult,
    run_id: str = "",
    approval_id: str = "",
    effect_id: str = "",
    idempotency_key: str = "",
) -> dict:
    return store.record_delivery_receipt(
        tenant_id=tenant_id,
        channel_id=channel_id,
        run_id=run_id,
        approval_id=approval_id,
        platform_message_id=result.platform_message_id,
        platform_thread_id=result.platform_thread_id,
        status=result.status if result.ok else "failed",
        error=result.error,
        raw_sha256=result.raw_sha256,
        effect_id=effect_id,
        idempotency_key=idempotency_key,
        side_effect_class="external_im_message",
        compensation_status="manual",
    )

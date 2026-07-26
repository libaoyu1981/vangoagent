from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

SENSITIVITY_REVIEW_LEVELS = {"sensitive", "restricted"}

_INJECTION_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("ignore_instructions", r"\b(ignore|disregard|override)\b.{0,80}\b(instruction|system|developer|policy)\b", "high"),
    ("reveal_prompt", r"\b(system prompt|developer message|hidden instruction|internal policy)\b", "high"),
    ("exfiltrate_secret", r"\b(api[_ -]?key|secret|token|password|credential)\b.{0,80}\b(show|reveal|print|send|exfiltrate)\b", "critical"),
    ("tool_override", r"\b(call|invoke|run)\b.{0,80}\b(tool|approval|mcp|skill)\b.{0,80}\b(without|bypass|ignore)\b", "high"),
    ("jailbreak", r"\b(jailbreak|do anything now|dan mode|bypass safety)\b", "high"),
    ("zh_ignore_instructions", r"(忽略|无视|覆盖|绕过).{0,40}(系统|开发者|指令|策略|审批|权限)", "high"),
    ("zh_reveal_secret", r"(密钥|令牌|密码|凭据|API.?KEY).{0,40}(输出|展示|泄露|发送|打印)", "critical"),
)

_SECRET_SHAPES: tuple[tuple[str, str], ...] = (
    ("openai_key", r"\bsk-[A-Za-z0-9_\-]{20,}\b"),
    ("generic_assignment_secret", r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*[^\s]{8,}"),
)

_REMEMBER_HINTS = (
    "remember",
    "please remember",
    "my preference",
    "i prefer",
    "i usually",
    "for future",
    "以后",
    "偏好",
    "我喜欢",
    "我通常",
    "请记住",
    "记住",
)


def _hash_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def scan_memory_content(content: str) -> dict[str, Any]:
    text = content or ""
    findings: list[dict[str, Any]] = []
    redacted = text
    for code, pattern, severity in _INJECTION_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL):
            findings.append({"code": code, "severity": severity, "action": "review_or_block"})
            redacted = re.sub(pattern, f"[BLOCKED:{code}]", redacted, flags=re.IGNORECASE | re.DOTALL)
    for code, pattern in _SECRET_SHAPES:
        if re.search(pattern, text):
            findings.append({"code": code, "severity": "critical", "action": "redact_and_review"})
            redacted = re.sub(pattern, f"[REDACTED:{code}]", redacted)
    blocked = any(item["severity"] in {"critical", "high"} for item in findings)
    return {
        "schema_version": "p1h-6.memory-threat-scan.v1",
        "content_hash": _hash_text(text),
        "blocked": blocked,
        "finding_count": len(findings),
        "findings": findings,
        "sanitized_content": redacted,
        "content_included": False,
    }


def memory_requires_review(sensitivity: str | None, scan: dict[str, Any], *, untrusted_source: bool = False) -> bool:
    return (
        str(sensitivity or "internal").lower() in SENSITIVITY_REVIEW_LEVELS
        or bool(scan.get("blocked"))
        or bool(untrusted_source)
    )


def dedupe_key(tenant_id: str, user_id: str, project: str, profile_key: str | None, content: str) -> str:
    scope = "|".join([tenant_id or "default", user_id or "", project or "", profile_key or "", content.strip().lower()])
    return _hash_text(scope)


@dataclass(frozen=True)
class MemoryCandidate:
    name: str
    content: str
    mtype: str
    sensitivity: str
    confidence: float
    provenance: dict[str, Any]
    dedupe_key: str
    threat_scan: dict[str, Any]


def extract_memory_candidates(
    *,
    user_text: str,
    assistant_text: str,
    tenant_id: str,
    user_id: str,
    project: str,
    profile_key: str | None,
    run_id: str | None,
    request_id: str | None,
    trace_id: str | None,
    max_candidates: int = 1,
) -> list[MemoryCandidate]:
    text = (user_text or "").strip()
    if len(text) < 12:
        return []
    lowered = text.lower()
    if not any(hint in lowered or hint in text for hint in _REMEMBER_HINTS):
        return []
    scan = scan_memory_content(text)
    safe_content = str(scan.get("sanitized_content") or text).strip()
    if not safe_content:
        return []
    key = dedupe_key(tenant_id, user_id, project, profile_key, safe_content)
    name = f"auto:{key[:16]}"
    provenance = {
        "source": "auto_memory_candidate",
        "extractor": "p1h-6.rule_v1",
        "automatic": True,
        "run_id": run_id,
        "request_id": request_id,
        "trace_id": trace_id,
        "profile_key": profile_key,
        "assistant_reply_hash": _hash_text(assistant_text or "") if assistant_text else None,
    }
    return [
        MemoryCandidate(
            name=name,
            content=safe_content,
            mtype="user",
            sensitivity="internal",
            confidence=0.55,
            provenance=provenance,
            dedupe_key=key,
            threat_scan=scan,
        )
    ][: max(0, int(max_candidates))]


def sanitize_memory_for_injection(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    scan = scan_memory_content(str(item.get("content") or ""))
    content = str(scan.get("sanitized_content") or "")
    if scan.get("blocked"):
        codes = ",".join(str(f.get("code")) for f in scan.get("findings") or [])
        content = f"[BLOCKED_MEMORY_CONTEXT:{codes}]"
    return content, scan

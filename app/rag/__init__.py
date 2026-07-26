"""Secure RAG primitives shared by project tools."""

from .policy import (
    build_acl_scope,
    build_rag_trace,
    decide_answerability,
    no_answer_payload,
)
from .provider import (
    KnowledgeMapping,
    RAG_EVIDENCE_STATE_KEY,
    RAG_TRACE_STATE_KEY,
    RagChunk,
    RagProviderError,
    RagProviderRegistry,
    RagRetrieveRequest,
    RagRetrieveResult,
)
from .ragflow import RagFlowConfig, RagFlowProviderAdapter, build_rag_registry
from .knowledge_registry import KnowledgeRegistryRecord, KnowledgeRegistryStore
from .eval_gate import (
    DEFAULT_EVAL_CASES_PATH,
    DEFAULT_EVAL_GATE_REPORT_PATH,
    DEFAULT_LIVE_EVAL_REPORT_PATH,
    P1_REQUIRED_CASE_TYPES,
    build_eval_gate_report,
    load_eval_case_specs,
    rollout_scope_eval_gate,
    run_eval_gate,
    summarize_records_eval_gate,
)
from .readiness import REQUIRED_METADATA_KEYS, assess_ragflow_readiness
from .rollout import RagRolloutDecision, RagRolloutPolicy, RagRolloutStore
from .types import AclScope, Citation, NoAnswer, RagDecision, RagTrace

__all__ = [
    "AclScope",
    "Citation",
    "KnowledgeMapping",
    "NoAnswer",
    "RAG_EVIDENCE_STATE_KEY",
    "RAG_TRACE_STATE_KEY",
    "RagChunk",
    "RagDecision",
    "RagFlowConfig",
    "RagFlowProviderAdapter",
    "KnowledgeRegistryRecord",
    "KnowledgeRegistryStore",
    "DEFAULT_EVAL_CASES_PATH",
    "DEFAULT_EVAL_GATE_REPORT_PATH",
    "DEFAULT_LIVE_EVAL_REPORT_PATH",
    "P1_REQUIRED_CASE_TYPES",
    "RagProviderError",
    "RagProviderRegistry",
    "RagRolloutDecision",
    "RagRolloutPolicy",
    "RagRolloutStore",
    "RagTrace",
    "RagRetrieveRequest",
    "RagRetrieveResult",
    "REQUIRED_METADATA_KEYS",
    "assess_ragflow_readiness",
    "build_eval_gate_report",
    "build_acl_scope",
    "build_rag_registry",
    "build_rag_trace",
    "decide_answerability",
    "load_eval_case_specs",
    "no_answer_payload",
    "rollout_scope_eval_gate",
    "run_eval_gate",
    "summarize_records_eval_gate",
]

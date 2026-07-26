"""Repository 协议 —— DB 中立。【P1 实现】

纪律：引擎/方言/补丁隔离在一处，DB 变成配置切换而非重写。
信创期换达梦/金仓只改实现，不改协议与调用方。
"""
from __future__ import annotations

from typing import Protocol


class Repository(Protocol):
    # 原子链式落库：单事务内 读全局 prev → 算 hash(body+prev) → insert，串行化防分叉（推荐路径）
    def append_audit_chained(self, fields: dict, body: str) -> str: ...
    async def append_audit(self, record: dict) -> None: ...                       # 旧路径（调用方自算 hash）
    async def last_audit_hash(self, thread_id: str | None = None) -> str: ...      # 缺省=全局最后一条 hash
    async def save_thread(self, thread_id: str, messages: list) -> None: ...       # 注：当前未实现，会话历史走 SessionRepository
    async def load_thread(self, thread_id: str) -> list: ...

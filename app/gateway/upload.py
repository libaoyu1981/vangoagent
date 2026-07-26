"""上传附件文本抽取（P2 #9，B 档：纯文本 + PDF/Word）。

只做"抽文本"——抽出的文本由网关拼进本轮用户消息喂给 agent（文档问答），不做向量化/RAG。
超长截断防爆上下文；不支持的类型快失败给清晰提示。
"""
from __future__ import annotations

import io
import os

MAX_CHARS = 50_000  # 抽取文本上限，超出截断
_TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".text", ""}


def extract_text(filename: str, data: bytes) -> tuple[str, bool]:
    """→ (文本, 是否截断)。不支持的类型 raise ValueError。"""
    ext = os.path.splitext((filename or "").lower())[1]  # 点文件(.gitignore)→ ext='' 归文本类
    if ext == ".pdf":
        text = _pdf(data)
    elif ext == ".docx":
        text = _docx(data)
    elif ext in _TEXT_EXT:
        text = data.decode("utf-8", errors="replace")
    elif ext == ".doc":
        raise ValueError("不支持旧版 .doc，请另存为 .docx 或 PDF 后上传")
    else:
        raise ValueError(f"不支持的文件类型：{ext or '未知'}（支持 txt/md/csv/json/pdf/docx）")
    text = text.strip()
    if len(text) > MAX_CHARS:
        return text[:MAX_CHARS] + "\n…（文档过长，已截断）", True
    return text, False


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def _docx(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    return "\n".join(p.text for p in d.paragraphs)

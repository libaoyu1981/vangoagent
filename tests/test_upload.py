"""附件抽取（P2 #9，B 档）：文本/Word/截断/不支持类型。"""
import io

import pytest

from app.gateway.upload import MAX_CHARS, extract_text


def test_text_files():
    assert extract_text("a.txt", "你好 hello".encode())[0] == "你好 hello"
    assert extract_text("x.csv", b"a,b\n1,2")[0] == "a,b\n1,2"
    assert extract_text("x.md", b"# H")[0] == "# H"


def test_docx():
    import docx

    d = docx.Document()
    d.add_paragraph("段落一")
    d.add_paragraph("段落二")
    buf = io.BytesIO()
    d.save(buf)
    text, trunc = extract_text("x.docx", buf.getvalue())
    assert "段落一" in text and "段落二" in text and trunc is False


def test_truncation():
    text, trunc = extract_text("big.txt", ("x" * (MAX_CHARS + 100)).encode())
    assert trunc is True and len(text) <= MAX_CHARS + 30


def test_unsupported_types_raise():
    with pytest.raises(ValueError):
        extract_text("a.exe", b"...")
    with pytest.raises(ValueError):
        extract_text("legacy.doc", b"...")  # 旧版 .doc 明确拒

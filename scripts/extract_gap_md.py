"""从 workflow 输出提取 finalMd，落盘成待审 md。"""
import io, json, re, sys
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

src = Path(r"C:\Users\libao\AppData\Local\Temp\claude\D--vango-btw\95ce1335-45fe-4bbb-bd1d-cac54ad8604c\tasks\webr52i2z.output")
raw = src.read_text(encoding="utf-8")

md = critique = ""
try:
    obj = json.loads(raw)
    md, critique = obj.get("finalMd", ""), obj.get("critique", "")
except Exception:
    # 兜底：result 可能被包了一层或非纯 JSON
    m = re.search(r'"finalMd"\s*:\s*"(.*?)"\s*,\s*"critique"', raw, re.S)
    if m:
        md = json.loads('"' + m.group(1) + '"')

if not md:
    print("未能提取 finalMd，文件前 300 字符：")
    print(raw[:300]); sys.exit(1)

# 去掉正文前的 agent 思考前言，从第一个 H1 开始
i = md.find("# Vango SuperAgent")
if i > 0:
    md = md[i:]

out = Path(r"D:\vango\vango-superagent\Vango SuperAgent 对标 Claude Code 差距分析与优化方案.md")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(md, encoding="utf-8")
print(f"已写入: {out}")
print(f"正文字数: {len(md)} 字符, {len(md.splitlines())} 行")
if critique:
    cp = out.parent / "Vango SuperAgent 对标 Claude Code 评审修订清单.md"
    cp.write_text(critique, encoding="utf-8")
    print(f"评审清单: {cp}")
print("\n=== 终稿前 70 行预览 ===")
print("\n".join(md.splitlines()[:70]))

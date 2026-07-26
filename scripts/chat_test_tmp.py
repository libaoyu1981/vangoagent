"""打 /v1/chat 一个问题，统计工具调用次数 + 取最终答案（验证技能纪律生效）。"""
import io, sys, json, httpx
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

Q = sys.argv[1] if len(sys.argv) > 1 else "陕西今年新能源相关的招标有哪些?"

r = httpx.post("http://127.0.0.1:48081/admin-api/system/auth/login",
               headers={"tenant-id": "1"}, json={"username": "admin", "password": "Vango@2026"}, timeout=10)
tok = r.json()["data"]["accessToken"]

tool_starts, final, tokens = [], "", 0
with httpx.stream("POST", "http://127.0.0.1:8000/v1/chat",
                  headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                  json={"message": Q}, timeout=180) as resp:
    event = None
    for line in resp.iter_lines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if event == "tool_start":
                try: tool_starts.append(json.loads(data).get("name"))
                except Exception: pass
            elif event == "token":
                tokens += 1
            elif event == "final":
                try: final = json.loads(data).get("content", "")
                except Exception: pass

print(f"问题：{Q}")
print(f"工具调用总次数：{len(tool_starts)}")
print(f"工具序列：{tool_starts}")
print(f"token 事件数：{tokens}")
print("=== 最终答案 ===")
print(final or "(空/未给 final)")

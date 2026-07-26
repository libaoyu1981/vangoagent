"""两轮对话测历史回灌：turn2 用追问，看模型是否记得 turn1 的上下文。"""
import io, sys, json, httpx
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

tok = httpx.post("http://127.0.0.1:48081/admin-api/system/auth/login",
                 headers={"tenant-id": "1"}, json={"username": "admin", "password": "Vango@2026"},
                 timeout=10).json()["data"]["accessToken"]
H = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


def chat(msg, thread_id=None):
    cid, final, ntool = thread_id, "", 0
    with httpx.stream("POST", "http://127.0.0.1:8000/v1/chat", headers=H,
                      json={"message": msg, "thread_id": thread_id}, timeout=180) as r:
        ev = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                d = json.loads(line[5:].strip() or "{}")
                if ev == "meta":
                    cid = d.get("conversation_id")
                elif ev == "tool_start":
                    ntool += 1
                elif ev == "final":
                    final = d.get("content", "")
    return cid, final, ntool


print("=== Turn 1 ===")
cid, a1, t1 = chat("陕西今年有多少条招标公告？")
print(f"thread={cid} tools={t1}\n答：{a1[:200]}\n")

print("=== Turn 2（追问，只有记得 turn1 才答得对）===")
_, a2, t2 = chat("那新疆呢？", thread_id=cid)
print(f"tools={t2}\n答：{a2[:300]}")

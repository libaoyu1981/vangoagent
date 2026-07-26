// Chat 后端 REST 核心：走 /v1（不能用 Vben requestClient——它前缀 /admin-api 指向 yudao）；
// 401 自愈由传入的 fetcher(authedFetch) 负责。纯函数：注入 fetcher + 显式 project/profileKey，
// 无响应式闭包，便于复用与测试（P1 解耦）。
import type { MsgFeedback } from './types';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

export async function apiJson(
  fetcher: Fetcher,
  path: string,
  project: string,
  profileKey: string,
  opts: RequestInit = {},
): Promise<any> {
  const r = await fetcher(`/v1${path}`, {
    ...opts,
    headers: {
      'Content-Type': 'application/json',
      'X-Vango-Project': project,
      ...(profileKey ? { 'X-Vango-Agent-Profile': profileKey } : {}),
      ...opts.headers,
    },
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function submitFeedback(
  fetcher: Fetcher,
  convId: string,
  messageTs: string,
  feedback: MsgFeedback,
): Promise<any> {
  const r = await fetcher(`/v1/conversations/${encodeURIComponent(convId)}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message_ts: messageTs,
      rating: feedback.rating,
      categories: feedback.categories || null,
      note: feedback.note || null,
    }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function fetchFeedback(
  fetcher: Fetcher,
  convId: string,
): Promise<MsgFeedback[]> {
  const r = await fetcher(`/v1/conversations/${encodeURIComponent(convId)}/feedback`);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const json = await r.json();
  return (json.data || []).map((fb: any) => ({
    rating: fb.rating,
    categories: fb.categories,
    note: fb.note,
    _ts: fb.message_ts,
  }));
}

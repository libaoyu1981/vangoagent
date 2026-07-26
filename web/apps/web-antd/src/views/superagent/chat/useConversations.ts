// Chat 会话列表状态与 REST 编排：加载 / 打开 / 删除 / 重命名 / 置顶。
// 从 index.vue 抽出为组合式（P1 架构解耦）。打开会话时用 message.ts 的回放函数把
// 持久化的 RunTrace 事件重建成消息里的工具/来源/计划。依赖父组件注入的 api 与共享状态。
import type { Ref } from 'vue';

import type { ChatMsg, Conversation, RunTraceEvent } from './types';

import { ref } from 'vue';

import { message } from 'ant-design-vue';

import { hydrateMessagesFromRunTrace, uid } from './message';

type Api = (path: string, opts?: RequestInit) => Promise<any>;

export function useConversations(deps: {
  api: Api;
  loading: Ref<boolean>;
  messages: Ref<ChatMsg[]>;
  navOpen: Ref<boolean>;
  newChat: () => void;
  scrollBottom: () => Promise<void> | void;
  threadId: Ref<string | undefined>;
}) {
  const { api, loading, messages, navOpen, newChat, scrollBottom, threadId } =
    deps;

  const conversations = ref<Conversation[]>([]);

  async function loadConversations() {
    try {
      const res = await api('/conversations');
      conversations.value = res.data || [];
    } catch {
      conversations.value = [];
    }
  }

  async function loadConversationEvents(cid: string) {
    // Long-running skill scripts can emit thousands of budget/model events before final.
    // The final event carries active_skill, so history hydration must fetch enough tail data.
    const res = await api(`/conversations/${cid}/events?limit=5000`);
    return (res.data || []) as RunTraceEvent[];
  }

  async function openConversation(c: Conversation) {
    if (loading.value) return;
    threadId.value = c.id;
    try {
      const res = await api(`/conversations/${c.id}/messages`);
      const nextMessages: ChatMsg[] = (res.data || [])
        .filter((m: any) => m.role === 'user' || m.role === 'assistant')
        .map((m: any) => {
          const atts = m.meta?.attachments || undefined;
          // 用户消息若带附件：按"精确文件名 marker"切掉文档正文只显示问题（用 atts[0].name 几乎零碰撞，避免普通正文含「附件：」被误截）
          let content = m.content;
          if (m.role === 'user' && atts?.length) {
            const idx = m.content.indexOf(`\n\n【附件：${atts[0].name}】\n`);
            if (idx !== -1) content = m.content.slice(0, idx);
          }
          return {
            id: uid(),
            role: m.role,
            content,
            tools: [],
            sources: [],
            attachments: atts,
            ts: m.created_at,
          };
        });
      try {
        const events = await loadConversationEvents(c.id);
        hydrateMessagesFromRunTrace(nextMessages, events);
      } catch {
        // Old conversations may not have run events; keep messages readable.
      }
      messages.value = nextMessages;
      try {
        const fbRes = await api(`/conversations/${c.id}/feedback`);
        for (const fb of fbRes.data || []) {
          const msg = nextMessages.find((m) => m.role === 'assistant' && m.ts === fb.message_ts);
          if (msg) msg.feedback = { rating: fb.rating, categories: fb.categories, note: fb.note };
        }
      } catch {
        // feedback load failure is non-blocking
      }
    } catch {
      message.error('打开会话失败，请重试');
      return;
    }
    scrollBottom();
  }

  async function deleteConversation(c: Conversation) {
    try {
      await api(`/conversations/${c.id}`, { method: 'DELETE' });
    } catch {
      message.error('删除会话失败，请重试');
      return; // 失败则保留，不从本地列表误删
    }
    conversations.value = conversations.value.filter((x) => x.id !== c.id);
    if (threadId.value === c.id) newChat();
  }

  async function clearConversationHistory(c: Conversation) {
    try {
      await api(`/conversations/${c.id}/messages`, { method: 'DELETE' });
    } catch {
      message.error('清除历史记录失败，请重试');
      return;
    }
    if (threadId.value === c.id) messages.value = [];
    message.success('历史记录已清除');
    loadConversations();
  }

  async function renameConversation(c: Conversation, title: string) {
    const prev = c.title;
    const setTitle = (t: string) => {
      conversations.value = conversations.value.map((x) =>
        x.id === c.id ? { ...x, title: t } : x,
      );
    };
    setTitle(title); // 乐观更新（不可变，不直接改 prop 项）
    try {
      await api(`/conversations/${c.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ title }),
      });
    } catch {
      setTitle(prev); // 回滚
      message.error('重命名失败，请重试');
    }
  }

  async function pinConversation(c: Conversation, pinned: boolean) {
    conversations.value = conversations.value
      .map((x) => (x.id === c.id ? { ...x, pinned: pinned ? 1 : 0 } : x))
      .toSorted((a, b) => (b.pinned || 0) - (a.pinned || 0)); // 置顶优先（稳定排序保留同级原序）
    try {
      await api(`/conversations/${c.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ pinned }),
      });
      loadConversations(); // 成功后回服务端真值（同组按 updated_at desc 权威排序，消除乐观漂移）
    } catch {
      message.error('操作失败，请重试');
      loadConversations(); // 失败也回真值
    }
  }

  function onOpenConv(c: Conversation) {
    openConversation(c);
    navOpen.value = false; // 移动端选会话后关抽屉
  }

  return {
    clearConversationHistory,
    conversations,
    deleteConversation,
    loadConversations,
    onOpenConv,
    openConversation,
    pinConversation,
    renameConversation,
  };
}

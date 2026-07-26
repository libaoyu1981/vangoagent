// Chat 流式对话心脏：runTurn 用 SSE(fetchEventSource) 驱动一轮问答——推用户/助手消息、
// 逐 token 渲染、工具事件(tool_start/tool_end)、来源聚合、计划单、令牌过期刷新重连、幂等收尾。
// 从 index.vue 抽出为组合式（P1 架构解耦）。currentCtrl 私有；lastTurnStats 供 header 状态条。
import type { Ref } from 'vue';

import type { ChatMsg } from './types';

import { reactive, ref, shallowRef } from 'vue';

import { fetchEventSource } from '@vben/request';

import { applyToolEndData, nowIso, planFromToolData, uid } from './message';

export function useChatStream(deps: {
  autoScroll: () => void;
  ensureAccessToken: () => Promise<null | string>;
  handleAuthExpired: () => void;
  loadConversations: () => Promise<void> | void;
  loading: Ref<boolean>;
  messages: Ref<ChatMsg[]>;
  profileKey: Ref<string>;
  project: Ref<string>;
  refreshAccessToken: () => Promise<null | string>;
  scrollBottom: () => Promise<void> | void;
  threadId: Ref<string | undefined>;
}) {
  const {
    autoScroll,
    ensureAccessToken,
    handleAuthExpired,
    loadConversations,
    loading,
    messages,
    profileKey,
    project,
    refreshAccessToken,
    scrollBottom,
    threadId,
  } = deps;

  const currentCtrl = shallowRef<AbortController | null>(null);
  const lastTurnStats = ref<null | { secs: string; tools: number }>(null); // header 状态条

  function stop() {
    currentCtrl.value?.abort();
    currentCtrl.value = null;
    loading.value = false;
  }

  async function runTurn(opts: {
    attachments?: { chars: number; name: string }[];
    displayText?: string;
    regenerate?: boolean;
    text: string;
    truncateTo?: number;
  }): Promise<ChatMsg> {
    const { text, displayText, attachments, truncateTo, regenerate } = opts;
    const isNew = !threadId.value;
    if (!regenerate) {
      messages.value.push({
        id: uid(),
        role: 'user',
        content: displayText ?? text, // 显示问题；附件正文只在发给后端的 text 里
        tools: [],
        sources: [],
        attachments,
        ts: nowIso(),
      });
    }
    const assistant = reactive<ChatMsg>({
      id: uid(),
      role: 'assistant',
      content: '',
      tools: [],
      sources: [],
      ts: nowIso(),
    });
    messages.value.push(assistant);
    loading.value = true;
    await scrollBottom();

    const t0 = performance.now();
    let curStep = 0;
    let sawToken = true; // token 后的首个 tool_start 视为新一步
    currentCtrl.value?.abort();
    const ctrl = new AbortController();
    currentCtrl.value = ctrl;
    let done = false;
    const finish = () => {
      if (done) return; // 幂等：final / error / onclose 多路径只执行一次
      done = true;
      if (currentCtrl.value === ctrl) {
        loading.value = false;
        currentCtrl.value = null;
      }
      ctrl.abort();
      // header 状态条：本轮工具数 + 墙钟耗时（无工具的闲聊不显示）
      lastTurnStats.value = assistant.tools.length > 0
        ? { tools: assistant.tools.length, secs: ((performance.now() - t0) / 1000).toFixed(1) }
        : null;
      if (assistant.tools.length > 0) {
        // 消息级徽标：每条助手消息尾常驻「N 工具 · M 步 · X.Xs」（企业级资源透明度）
        assistant.stats = {
          tools: assistant.tools.length,
          steps: assistant.tools.at(-1)?.step ?? 1,
          secs: ((performance.now() - t0) / 1000).toFixed(1),
        };
      }
      // stop()/断流残留的 running 工具归一化为 done（回放路径 hydrate 已有同款兜底），
      // 否则时间线头「思考执行结束」与卡内永久转圈自相矛盾
      for (const t of assistant.tools) {
        if (t.status === 'running') t.status = 'done';
      }
      if (isNew) loadConversations(); // 新会话产生后刷新侧栏
    };
    let authRetried = false;
    const stream = async () => {
      const token = await ensureAccessToken();
      if (!token) {
        handleAuthExpired();
        throw new Error('__auth_expired__');
      }
      return fetchEventSource('/v1/chat', {
        method: 'post',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
          'X-Vango-Project': project.value, // 项目=能力域：决定工具集/技能/RBAC 域
          ...(profileKey.value ? { 'X-Vango-Agent-Profile': profileKey.value } : {}),
        },
        openWhenHidden: true,
        signal: ctrl.signal,
        async onopen(resp: Response) {
          if (resp.ok) return; // 正常 SSE 连接
          if (resp.status === 401 && !authRetried) {
            authRetried = true; // 令牌过期：刷新后由外层用新 token 重连一次
            const refreshed = await refreshAccessToken();
            if (!refreshed) throw new Error('__auth_expired__');
            throw new Error('__auth_retry__');
          }
          throw new Error(`open_failed_${resp.status}`);
        },
        body: JSON.stringify({
          message: text,
          thread_id: threadId.value,
          truncate_to: truncateTo ?? null,
          regenerate,
          attachments: attachments ?? null,
          profile_key: profileKey.value || null,
        }),
        onmessage(ev) {
          if (!ev.event) return;
          const data = ev.data ? JSON.parse(ev.data) : {};
          switch (ev.event) {
            case 'error': {
              // 后端 gen() 错误边界发来的服务端错误（此前被前端丢弃）
              assistant.error = data.message || '服务端处理出错';
              finish();
              break;
            }
            case 'final': {
              if (data.content !== null && data.content !== undefined)
                assistant.content = data.content;
              assistant.finishReason = data.finish_reason;
              assistant.activeSkill = data.active_skill || assistant.activeSkill;
              assistant.skillPackage = data.skill_package || assistant.skillPackage;
              assistant.skillVersion = data.skill_version || assistant.skillVersion;
              if (data.usage) assistant.usage = data.usage;
              finish();
              break;
            }
            case 'meta': {
              threadId.value = data.conversation_id;
              break;
            }
            case 'reasoning': {
              assistant.reasoning = (assistant.reasoning || '') + (data.text ?? '');
              autoScroll();
              break;
            }
            case 'token': {
              assistant.content += data.text ?? '';
              sawToken = true;
              autoScroll();
              break;
            }
            case 'tool_end': {
              const t =
                assistant.tools.find((x) => x.toolCallId && x.toolCallId === data.tool_call_id) ||
                assistant.tools.find((x) => x.name === data.name && x.status === 'running');
              if (t) {
                // 把后端富 meta 全部接住（可展开工具卡用），并和历史 RunTrace 回放共用解析规则
                applyToolEndData(t, data);
              }
              // 来源/引用：聚合本轮各工具的 sources 到答案下方（来源卡）
              if (Array.isArray(data.sources) && data.sources.length > 0) {
                assistant.sources.push(...data.sources);
              }
              // 计划单：yc_record_plan 工具结果 → 在助手消息内渲染制式计划单
              const plan = planFromToolData(data);
              if (plan) assistant.plan = plan;
              break;
            }
            case 'tool_start': {
              if (sawToken) {
                curStep += 1;
                sawToken = false;
              }
              assistant.tools.push({
                name: data.name,
                status: 'running',
                args: data.args,
                step: curStep,
                toolCallId: data.tool_call_id,
                runId: data.run_id,
                eventSeq: data.seq,
              });
              break;
            }
          }
        },
        onclose() {
          finish(); // 正常关闭也走 finish（幂等，含新会话刷新侧栏）
        },
        onerror(err) {
          if (String((err as Error)?.message).includes('__auth_expired__'))
            throw err;
          if (String((err as Error)?.message).includes('__auth_retry__')) throw err; // 冒泡到外层刷新后重连
          // 用户主动停止(abort)不算错误：不标错误条、不触发 send() 还原输入
          if (!ctrl.signal.aborted) {
            assistant.error = `连接错误：${String(err)}`;
          }
          finish(); // 收尾：loading/ctrl 复位 + 统计 +（新会话）刷侧栏；幂等
          throw err; // 阻止自动重连
        },
      });
    };
    try {
      await stream();
    } catch (error) {
      const errMessage = String((error as Error)?.message);
      if (errMessage.includes('__auth_expired__')) {
        if (!ctrl.signal.aborted) assistant.error = '登录已过期，请重新登录';
        finish();
        handleAuthExpired();
      } else if (errMessage.includes('__auth_retry__')) {
        try {
          await stream(); // 用刷新后的新 token 重连一次
        } catch (retryError) {
          if (String((retryError as Error)?.message).includes('__auth_expired__')) {
            handleAuthExpired();
          }
          if (!ctrl.signal.aborted) assistant.error = '登录已过期，请重新登录';
          finish();
        }
      } else {
        if (currentCtrl.value === ctrl) loading.value = false;
      }
    }
    // 用户 stop()（外部 signal abort）时 fetchEventSource 会静默 resolve——
    // 不走 final/onclose/onerror 任何一个入口，必须在这里兜底收尾（finish 幂等，正常路径零影响）
    finish();
    return assistant;
  }

  return { lastTurnStats, runTurn, stop };
}

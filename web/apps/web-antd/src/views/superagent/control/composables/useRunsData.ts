import type {
  AdminRunSummary,
  RunEvidenceExport,
  RunTraceEvent,
} from '../types';
import type { ControlRefreshContext } from './controlRefreshTypes';

import { computed, ref } from 'vue';

import {
  getAdminRuns,
  getConversationEvents,
  getConversationEvidence,
  getRunEvents,
  getRunEvidence,
} from '#/api/superagent/control';

import {
  CONTROL_CONVERSATION_EVENTS_LIMIT,
  CONTROL_CONVERSATION_EVIDENCE_LIMIT,
  CONTROL_RUNS_LIMIT,
  CONTROL_VISIBLE_TRACE_LIMIT,
} from '../controlListAudit';

export function useRunsData(context: ControlRefreshContext) {
  const conversationId = ref('');
  const evidenceExport = ref<null | RunEvidenceExport>(null);
  const runSummaries = ref<AdminRunSummary[]>([]);
  const runSummary = ref<Record<string, any>>({});
  const selectedRunId = ref('');
  const traceEvents = ref<RunTraceEvent[]>([]);
  const visibleTraceEvents = computed(() =>
    traceEvents.value.slice(-CONTROL_VISIBLE_TRACE_LIMIT),
  );

  async function refreshRunExplorer(filters: { eventType?: string; runId?: string; threadId?: string; user?: string } = {}) {
    await context.guardedRefresh(
      'runExplorer',
      () =>
        getAdminRuns(context.project.value, context.profileKey.value, {
          ...filters,
          limit: CONTROL_RUNS_LIMIT,
        }),
      (result) => {
        runSummaries.value = result.data || [];
        runSummary.value = result.summary || {};
        delete context.errors.value.runExplorer;
      },
      (error) => {
        runSummaries.value = [];
        runSummary.value = {};
        context.errors.value.runExplorer = context.errorMessage(error);
      },
    );
  }

  async function refreshRunTraceByRun(nextRunId = selectedRunId.value) {
    selectedRunId.value = nextRunId || '';
    if (!selectedRunId.value) {
      traceEvents.value = [];
      evidenceExport.value = null;
      return;
    }
    await context.guardedRefresh(
      'runTrace',
      () =>
        getRunEvents(
          selectedRunId.value,
          context.project.value,
          context.profileKey.value,
        ),
      (result) => {
        traceEvents.value = result.data || [];
        conversationId.value = traceEvents.value[0]?.thread_id || conversationId.value;
        delete context.errors.value.runs;
      },
      (error) => {
        traceEvents.value = [];
        context.errors.value.runs = context.errorMessage(error);
      },
    );
  }

  async function refreshRunEvidence(nextRunId = selectedRunId.value) {
    selectedRunId.value = nextRunId || '';
    if (!selectedRunId.value) {
      evidenceExport.value = null;
      return;
    }
    await context.guardedRefresh(
      'runEvidence',
      () =>
        getRunEvidence(
          selectedRunId.value,
          context.project.value,
          context.profileKey.value,
        ),
      (result) => {
        evidenceExport.value = result.data || null;
        delete context.errors.value.evidence;
      },
      (error) => {
        evidenceExport.value = null;
        context.errors.value.evidence = context.errorMessage(error);
      },
    );
  }

  async function refreshTrace(nextConversationId = conversationId.value) {
    conversationId.value = nextConversationId || '';
    if (!conversationId.value) {
      traceEvents.value = [];
      evidenceExport.value = null;
      selectedRunId.value = '';
      delete context.errors.value.runs;
      return;
    }
    await context.guardedRefresh(
      'conversationTrace',
      () =>
        getConversationEvents(
          conversationId.value,
          context.project.value,
          context.profileKey.value,
          CONTROL_CONVERSATION_EVENTS_LIMIT,
        ),
      (result) => {
        traceEvents.value = result.data || [];
        selectedRunId.value = traceEvents.value[0]?.run_id || '';
        delete context.errors.value.runs;
      },
      (error) => {
        traceEvents.value = [];
        context.errors.value.runs = context.errorMessage(error);
      },
    );
  }

  async function refreshEvidence(nextConversationId = conversationId.value) {
    conversationId.value = nextConversationId || '';
    if (!conversationId.value) {
      evidenceExport.value = null;
      delete context.errors.value.evidence;
      return;
    }
    await context.guardedRefresh(
      'conversationEvidence',
      () =>
        getConversationEvidence(
          conversationId.value,
          context.project.value,
          context.profileKey.value,
          CONTROL_CONVERSATION_EVIDENCE_LIMIT,
        ),
      (result) => {
        evidenceExport.value = result.data || null;
        selectedRunId.value = evidenceExport.value?.run?.run_id || selectedRunId.value;
        delete context.errors.value.evidence;
      },
      (error) => {
        evidenceExport.value = null;
        context.errors.value.evidence = context.errorMessage(error);
      },
    );
  }

  return {
    conversationId,
    evidenceExport,
    refreshEvidence,
    refreshRunEvidence,
    refreshRunExplorer,
    refreshRunTraceByRun,
    refreshTrace,
    runSummaries,
    runSummary,
    selectedRunId,
    traceEvents,
    visibleTraceEvents,
  };
}

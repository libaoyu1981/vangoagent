import type { ApprovalRecord } from '../types';
import type { ControlRefreshContext } from './controlRefreshTypes';

import { ref } from 'vue';

import { getAdminApprovals } from '#/api/superagent/control';

import { CONTROL_APPROVALS_LIMIT } from '../controlListAudit';

export function useApprovalsData(context: ControlRefreshContext) {
  const approvals = ref<ApprovalRecord[]>([]);
  const approvalSummary = ref<Record<string, number>>({});

  async function refreshApprovals(status?: string) {
    await context.guardedRefresh(
      'approvals',
      () => getAdminApprovals(context.project.value, status, CONTROL_APPROVALS_LIMIT),
      (result) => {
        approvals.value = result.data || [];
        approvalSummary.value = result.summary || {};
        delete context.errors.value.approvals;
      },
      (error) => {
        approvals.value = [];
        approvalSummary.value = {};
        context.errors.value.approvals = context.errorMessage(error);
      },
    );
  }

  return {
    approvalSummary,
    approvals,
    refreshApprovals,
  };
}

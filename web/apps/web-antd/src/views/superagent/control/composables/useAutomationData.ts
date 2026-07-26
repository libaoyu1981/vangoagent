import type { AutomationStatus } from '../types';
import type { ControlRefreshContext } from './controlRefreshTypes';

import { ref } from 'vue';

import {
  fireDueAutomation,
  getAdminAutomationStatus,
} from '#/api/superagent/control';

export function useAutomationData(context: ControlRefreshContext) {
  const automationStatus = ref<AutomationStatus | null>(null);
  const automationSummary = ref<Record<string, any>>({});

  async function refreshAutomation() {
    await context.guardedRefresh(
      'automation',
      () =>
        getAdminAutomationStatus(
          context.project.value,
          context.profileKey.value,
        ),
      (result) => {
        automationStatus.value = result.data || null;
        automationSummary.value = result.summary || {};
        delete context.errors.value.automation;
      },
      (error) => {
        automationStatus.value = null;
        automationSummary.value = {};
        context.errors.value.automation = context.errorMessage(error);
      },
    );
  }

  async function runAutomationFireDue(reason = 'manual fire due') {
    await fireDueAutomation(context.project.value, context.profileKey.value, reason);
    await refreshAutomation();
  }

  return {
    automationStatus,
    automationSummary,
    refreshAutomation,
    runAutomationFireDue,
  };
}

import type { ImStatus } from '../types';
import type { ControlRefreshContext } from './controlRefreshTypes';

import { ref } from 'vue';

import { getAdminImStatus } from '#/api/superagent/control';

export function useEnterpriseImData(context: ControlRefreshContext) {
  const enterpriseImStatus = ref<ImStatus | null>(null);
  const enterpriseImSummary = ref<Record<string, any>>({});

  async function refreshEnterpriseIm() {
    await context.guardedRefresh(
      'enterpriseIm',
      () =>
        getAdminImStatus(
          context.project.value,
          context.profileKey.value,
        ),
      (result) => {
        enterpriseImStatus.value = result.data || null;
        enterpriseImSummary.value = result.summary || {};
        delete context.errors.value.enterpriseIm;
      },
      (error) => {
        enterpriseImStatus.value = null;
        enterpriseImSummary.value = {};
        context.errors.value.enterpriseIm = context.errorMessage(error);
      },
    );
  }

  return {
    enterpriseImStatus,
    enterpriseImSummary,
    refreshEnterpriseIm,
  };
}

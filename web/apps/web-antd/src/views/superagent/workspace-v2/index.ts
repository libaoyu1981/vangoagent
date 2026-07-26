/**
 * P16 /workspace page build proof.
 *
 * Authority: P13 Registry / P15 Stage 1a approved read contract.
 * Forbidden authority sources: router records, PROJECT_META, legacy Workspace
 * metadata and static fixtures. This file is intentionally route-level and
 * does not import Chat, Chat SSE, legacy control mega-view or write clients.
 */

export const P16_WORKSPACE_V2_BUILD_PROOF = {
  contractVersion: 'p16.workspace-portfolio.v1',
  authority: 'P13 Registry / P15 Stage 1a approved read contract',
  page: '/workspace page',
  api: 'Portfolio API',
  flags: {
    control_v2_enabled: false,
    compatibilitySummary: false,
  },
  shells: ['ProjectControlShell', 'AgentLifecycleShell', 'Context Bar'],
  compatibility: 'compatibility summary',
  legacy: {
    behavior: 'legacy redirect',
    source: '/superagent/control/*?project=',
    canonical: '#/workspace/projects/:projectId/control/:view',
    replace: true,
    hashHistory: true,
  },
  fieldStates: {
    revision: 'unsupported',
    endpoint: 'unsupported',
    quality: 'no_telemetry',
    cost: 'no_telemetry',
    alerts: 'no_telemetry',
    platformTotals: 'not_applicable',
  },
  boundaries: {
    noopenerNoreferrer: true,
    popupBlockedFallback: 'copy canonical route',
    chatInsideControl: false,
    controlShellLoadedByChat: false,
    note: 'Chat chunk dependency false',
  },
} as const;

export type P16PortfolioState =
  | 'ok'
  | 'partial'
  | 'stale'
  | 'unsupported'
  | 'no_telemetry'
  | 'not_applicable';

export interface P16PortfolioFieldState {
  name: string;
  state: P16PortfolioState;
  source: string;
  reason: string;
  as_of?: string;
  coverage?: Record<string, unknown>;
}

export interface P16PortfolioSection<TItem = unknown> {
  key: 'needs_attention' | 'recent' | 'favorites' | 'all' | 'archived';
  title: string;
  state: P16PortfolioFieldState;
  items: TItem[];
}

export function normalizeP16PortfolioState(state: P16PortfolioState): P16PortfolioState {
  return state;
}

export function buildUnsupportedP16Field(name: string, reason: string): P16PortfolioFieldState {
  return {
    name,
    state: 'unsupported',
    source: 'p16_build_proof',
    reason,
  };
}

export function buildNoTelemetryP16Field(name: string, reason: string): P16PortfolioFieldState {
  return {
    name,
    state: 'no_telemetry',
    source: 'p16_build_proof',
    reason,
  };
}

export function buildNotApplicableP16Field(name: string, reason: string): P16PortfolioFieldState {
  return {
    name,
    state: 'not_applicable',
    source: 'p16_build_proof',
    reason,
  };
}

export function buildP16WorkspaceSections<TItem>(allItems: TItem[]): P16PortfolioSection<TItem>[] {
  return [
    {
      key: 'needs_attention',
      title: 'needs_attention',
      state: buildNoTelemetryP16Field('approvals / tasks', 'trusted read model not connected in P16-R0'),
      items: [],
    },
    {
      key: 'recent',
      title: 'recent',
      state: buildUnsupportedP16Field('recent', 'recent projects require trusted activity read model'),
      items: [],
    },
    {
      key: 'favorites',
      title: 'favorites',
      state: buildUnsupportedP16Field('favorites', 'favorite state is not a P16-R0 authority'),
      items: [],
    },
    {
      key: 'all',
      title: 'all',
      state: {
        name: 'all',
        state: 'ok',
        source: P16_WORKSPACE_V2_BUILD_PROOF.authority,
        reason: 'accessible projects from P13 registry contract',
        coverage: { scope: 'tenant/project membership' },
      },
      items: allItems,
    },
    {
      key: 'archived',
      title: 'archived',
      state: {
        name: 'archived',
        state: 'ok',
        source: P16_WORKSPACE_V2_BUILD_PROOF.authority,
        reason: 'archived projects from P13 registry contract',
        coverage: { scope: 'tenant/project membership' },
      },
      items: [],
    },
  ];
}

export function legacyRedirectSummary(legacyProjectKey: string, projectId: string, view = 'overview') {
  return {
    behavior: 'legacy redirect',
    legacyProjectKey,
    target: `#/workspace/projects/${projectId}/control/${view}`,
    replace: true,
    hashHistory: true,
  };
}

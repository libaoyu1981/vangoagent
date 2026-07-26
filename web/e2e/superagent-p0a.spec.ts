import AxeBuilder from '@axe-core/playwright';
import { expect, test } from 'playwright/test';

import { applyAuthBaseline, expectNoClientCrash } from './helpers/auth';

const FIXED_TIME = '2026-07-03T08:00:00+08:00';
const CONTROL_SCREENSHOT_PATHS = {
  approvals: '/superagent/control/governance/approvals',
  automation: '/superagent/control/governance/automation',
  im: '/superagent/control/governance/im',
  overview: '/superagent/control/overview',
  rag: '/superagent/control/knowledge/rag',
  runs: '/superagent/control/cockpit/runs',
} as const;
const CONTROL_SCREENSHOT_READY_TEXT: Record<keyof typeof CONTROL_SCREENSHOT_PATHS, string> = {
  approvals: '写路径审批',
  automation: '自动化任务',
  im: 'IM 通道',
  overview: '运行总览',
  rag: 'RAGFlow 运维面',
  runs: 'run_fixe',
};
const CONTROL_FIXTURE_ACCESS_STATE = {
  accessCodes: ['*'],
  accessToken: 'e2e-superagent-control-token',
  isAccessChecked: false,
  refreshToken: 'e2e-superagent-control-refresh-token',
  tenantId: '1',
  visitTenantId: '1',
};
type ControlFixtureOptions = {
  overviewMode?: 'empty' | 'error' | 'normal' | 'noTelemetry';
  projectRace?: boolean;
  scopeRace?: boolean;
};

type AxeViolation = {
  help: string;
  id: string;
  impact?: string | null;
  nodes: Array<{ failureSummary?: string; target: string[] }>;
};

function formatAxeViolations(violations: AxeViolation[]) {
  return JSON.stringify(
    violations.map((violation) => ({
      help: violation.help,
      id: violation.id,
      impact: violation.impact,
      nodes: violation.nodes.slice(0, 5).map((node) => ({
        failureSummary: node.failureSummary,
        target: node.target,
      })),
    })),
    null,
    2,
  );
}

test.beforeEach(async ({ page }) => {
  await applyAuthBaseline(page);
});

async function installSuperAgentControlFixture(
  page: Parameters<typeof applyAuthBaseline>[0],
  options: ControlFixtureOptions = {},
) {
  await page.addInitScript(
    ({ state }) => {
      const namespaces = [
        'vango-agent-web-5.7.0-dev',
        'vango-agent-web-5.7.0-prod',
        'vango-agent-web-undefined-dev',
        'vben-admin-5.7.0-dev',
      ];
      for (const namespace of namespaces) {
        window.localStorage.setItem(`${namespace}-core-access`, JSON.stringify(state));
      }
    },
    { state: CONTROL_FIXTURE_ACCESS_STATE },
  );

  const json = (data: unknown) => ({
    body: JSON.stringify(data),
    contentType: 'application/json',
  });

  await page.route('**/system/auth/get-permission-info', async (route) => {
    await route.fulfill(json({
      code: 0,
      data: {
        menus: [],
        permissions: ['*'],
        roles: ['admin'],
        user: {
          id: 1,
          nickname: '控制台审查员',
          username: 'console-admin',
        },
      },
    }));
  });

  await page.route('**/system/auth/refresh-token**', async (route) => {
    await route.fulfill(json({
      code: 0,
      data: {
        accessToken: CONTROL_FIXTURE_ACCESS_STATE.accessToken,
        refreshToken: CONTROL_FIXTURE_ACCESS_STATE.refreshToken,
      },
    }));
  });

  await page.route('**/system/dict-data/simple-list', async (route) => {
    await route.fulfill(json({ code: 0, data: [] }));
  });

  await page.route('**/system/notify-message/get-unread-count', async (route) => {
    await route.fulfill(json({ code: 0, data: 0 }));
  });

  await page.route('**/health**', async (route) => {
    await route.fulfill(json({
      ok: true,
      model_registry: { default: 'mock-model' },
      status: 'ok',
    }));
  });

  await page.route('**/ready**', async (route) => {
    await route.fulfill(json({
      dependencies: {
        database: { ok: true },
        redis: { ok: true },
      },
      ok: true,
    }));
  });

  await page.route('**/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/v1/, '');
    const project =
      route.request().headers()['x-vango-project'] ||
      url.searchParams.get('project') ||
      'biao';
    const profileKey = route.request().headers()['x-vango-agent-profile'] || '';
    if (options.projectRace) {
      await new Promise((resolve) => setTimeout(resolve, project === 'biao' ? 180 : 5));
    }
    if (options.scopeRace) {
      await new Promise((resolve) => setTimeout(resolve, profileKey === 'default' ? 180 : 5));
    }
    if (options.overviewMode === 'error') {
      await route.fulfill({
        ...json({ detail: 'fixture_control_plane_unavailable' }),
        status: 503,
      });
      return;
    }
    await route.fulfill(json(mockV1(path, { project, profileKey }, options)));
  });
}

async function replaceControlProjectRoute(
  page: Parameters<typeof applyAuthBaseline>[0],
  project: string,
) {
  await page.evaluate(
    async ({ path, project }) => {
      const app = (document.querySelector('#app') as any)?.__vue_app__;
      const router = app?.config?.globalProperties?.$router;
      if (!router || typeof router.replace !== 'function') {
        throw new Error('e2e_router_unavailable');
      }
      await router.replace({ path, query: { project } });
    },
    { path: CONTROL_SCREENSHOT_PATHS.overview, project },
  );
}

function mockEmptyV1(path: string, { project, profileKey }: { project: string; profileKey: string }) {
  const exactScope = { project, profile_key: profileKey, profile_scope: 'exact', tenant_id: '1' };
  const projectScope = { project, profile_key: null, profile_scope: 'not_applicable', tenant_id: '1' };
  if (
    [
      '/agent/profiles',
      '/agent/tool-catalog',
      '/mcp/servers',
      '/extensions/packages',
      '/extensions/skills',
      '/admin/knowledge/registry',
    ].includes(path)
  ) {
    return { scope: exactScope, data: [], summary: {} };
  }
  if (['/admin/mcp/tools', '/admin/approvals'].includes(path)) {
    return { scope: projectScope, data: [], summary: {} };
  }
  if (
    [
      '/admin/control-plane/status',
      '/admin/budget/status',
      '/admin/rag/status',
    ].includes(path)
  ) {
    return { data: { scope: exactScope } };
  }
  if (path === '/admin/secrets/status') {
    return { data: [], summary: {} };
  }
  return { scope: exactScope, data: [], summary: {} };
}

function mockV1(
  path: string,
  { project, profileKey }: { project: string; profileKey: string },
  options: ControlFixtureOptions = {},
) {
  if (options.overviewMode === 'empty') {
    return mockEmptyV1(path, { project, profileKey });
  }
  const exactScope = { project, profile_key: profileKey, profile_scope: 'exact', tenant_id: '1' };
  const projectScope = { project, profile_key: null, profile_scope: 'not_applicable', tenant_id: '1' };
  if (path === '/agent/profiles') {
    return {
      authz_source: 'yudao',
      scope: exactScope,
      data: [
        {
          key: 'default',
          name: '默认 Agent',
          project_code: 'biao',
          model: 'mock-model',
        },
        {
          key: 'strict',
          name: '严格 Agent',
          project_code: 'biao',
          model: 'mock-model',
        },
      ],
    };
  }
  if (path === '/agent/tool-catalog') {
    return {
      authz_source: 'yudao',
      scope: exactScope,
      data: [
        {
          display_name: '公告检索',
          tool_name: 'notice_search',
          required_permissions: ['agent:biao:notice:search'],
          requires_approval: false,
          risk_level: 'low',
          source: 'builtin',
          surface: 'tool',
        },
        {
          display_name: '计划提交',
          mcp_server: 'mock-mcp',
          related_skills: ['plan_skill'],
          sandbox_profile: 'restricted',
          side_effect: 'write',
          tool_name: 'plan_submit',
          required_permissions: ['agent:yanchang:plan:write'],
          requires_approval: true,
          risk_level: 'high',
          source: 'runtime',
          surface: 'tool',
        },
      ],
    };
  }
  if (path === '/mcp/servers') {
    return {
      scope: exactScope,
      data: [
        {
          enabled: true,
          health: { status: 'healthy', tool_count: 1 },
          name: 'mock-mcp',
          transport: 'http',
          runtime: { status: 'ready' },
          tools: [{ name: 'mock_search', requires_approval: false }],
        },
      ],
    };
  }
  if (path === '/extensions/packages') {
    return {
      scope: exactScope,
      data: [
        {
          display_name: '计划扩展包',
          enabled: true,
          id: 'pkg_fixed',
          risk_level: 'medium',
          signature: { status: 'verified' },
          skills: ['plan_skill'],
          status: 'enabled',
          tools: ['plan_submit'],
          version: '1.0.0',
        },
      ],
    };
  }
  if (path === '/extensions/skills') {
    return {
      scope: exactScope,
      data: [
        {
          allowed_tools: ['plan_submit'],
          display_name: '计划技能',
          enabled: true,
          name: 'plan_skill',
          package: 'pkg_fixed',
          risk_level: 'medium',
          security: { signature_status: 'verified' },
          source: 'runtime',
        },
      ],
    };
  }
  if (path === '/admin/control-plane/status') {
    return {
      data: {
        scope: exactScope,
        observability: {
          summary: { events: 12, runs: 3 },
          trace_contract: { traceparent_supported: true },
        },
        p1_close_readiness: {
          decision: 'ready',
          gates: { secretref: true, approvals: true, im: true },
        },
      },
    };
  }
  if (path === '/admin/mcp/tools') {
    return {
      scope: projectScope,
      data: [
        {
          display_name: '计划提交',
          enabled: true,
          health_status: 'healthy',
          mcp_server: 'mock-mcp',
          mcp_tool: 'submit_plan',
          network_access: 'allowlist',
          requires_approval: true,
          risk_level: 'high',
          sandbox_profile: 'restricted',
          side_effect: 'write',
          tool_name: 'plan_submit',
        },
      ],
    };
  }
  if (path === '/admin/skills/proposals') {
    return {
      scope: projectScope,
      data: [
        {
          archive_retained: true,
          content_included: false,
          proposal_id: 'skill_prop_fixed_001',
          requested_by: 'console-admin',
          scan: {
            blockers: [],
            signature: { status: 'verified' },
            warnings: ['network review required'],
          },
          secret_included: false,
          sha256: 'abcdef1234567890',
          skill_name: 'plan_skill',
          status: 'pending_review',
        },
      ],
      summary: { pending_review: 1 },
    };
  }
  if (path === '/admin/skills/proposals/skill_prop_fixed_001/diff') {
    return {
      data: {
        scope: exactScope,
        content_included: false,
        fields: [{ changed: true, field: 'allowed_tools' }],
        proposal_id: 'skill_prop_fixed_001',
        scan: { signature: { status: 'verified' } },
      },
    };
  }
  if (path === '/admin/approvals') {
    return {
      scope: projectScope,
      data: [
        {
          approval_id: 'appr_fixed_001',
          created_at: FIXED_TIME,
          preview: { action: 'plan_submit', amount: 120 },
          project: 'biao',
          request_id: 'req_fixed_001',
          run_id: 'run_fixed_001',
          status: 'pending',
          thread_id: 'thread_fixed_001',
          tool_name: 'plan_submit',
          updated_at: FIXED_TIME,
          user_id: 'operator-a',
        },
      ],
      summary: { pending: 1 },
    };
  }
  if (path === '/admin/automation/status') {
    return {
      data: {
        scope: exactScope,
        hard_rules: { im_enabled_default_false: true },
        jobs: [
          {
            job_id: 'job_fixed_001',
            name: '日报生成',
            status: 'enabled',
            updated_at: FIXED_TIME,
          },
        ],
        recent_runs: [
          {
            job_id: 'job_fixed_001',
            run_id: 'run_fixed_001',
            status: 'succeeded',
            updated_at: FIXED_TIME,
          },
        ],
        webhooks: [
          {
            mapping_id: 'hook_fixed_001',
            path: '/hooks/fixed',
            status: 'enabled',
          },
        ],
      },
      summary: {
        job_statuses: { enabled: 1 },
        webhook_statuses: { enabled: 1 },
      },
    };
  }
  if (path === '/admin/im/status') {
    return {
      data: {
        bindings: [
          {
            binding_id: 'bind_fixed_001',
            provider_user_id_hash: 'hash_user_fixed',
            status: 'approved',
            user_id: 'operator-a',
          },
        ],
        channels: [
          {
            channel_id: 'im_fixed_001',
            connection_mode: 'websocket',
            connection_state: 'healthy',
            provider: 'feishu',
            status: 'enabled',
          },
        ],
        delivery_receipts: [
          {
            channel_id: 'im_fixed_001',
            platform_message_id: 'msg_fixed_001',
            receipt_id: 'receipt_fixed_001',
            run_id: 'run_fixed_001',
            status: 'sent',
          },
        ],
        dispatch_queue: [
          {
            dispatch_id: 'dispatch_fixed_001',
            event_id: 'evt_fixed_001',
            status: 'accepted',
          },
        ],
        events: [
          {
            dispatch_status: 'accepted',
            event_id: 'evt_fixed_001',
            ingress_status: 'accepted',
          },
        ],
        hard_rules: { im_enabled_default_false: true },
      },
      summary: {
        binding_statuses: { approved: 1 },
        channel_statuses: { enabled: 1 },
      },
    };
  }
  if (path === '/admin/budget/status') {
    return {
      data: {
        scope: exactScope,
        effective_limits: { daily_runs: 100, daily_tokens: 50_000 },
        events: {
          latest_budget_window: 'budget_window_fixed_001',
          latest_denial: 'none',
        },
        kill_switch: false,
      },
    };
  }
  if (path === '/admin/rag/status') {
    const response: any = {
      data: {
        scope: exactScope,
        config_migration: {
          domains: {
            rag_policy: {
              active_version: 2,
              approved_count: 1,
              bootstrap_fallback: false,
              file_vs_active_diff: { count: 1, hash: 'config_diff_hash_001' },
              latest_version: 3,
              proposed_count: 1,
              schema_version: 'p1h.config-domain.v1',
              version_count: 3,
              versions: [
                { status: 'applied', version: 2 },
                { status: 'proposed', version: 3 },
              ],
            },
          },
          summary: { diff_count: 1, proposed: 1 },
        },
        eval_gate: {
          data: [
            {
              failed_gates: [],
              metrics: { groundedness: 0.98, no_answer_rate: 0.01 },
            },
          ],
          summary: { passed: 1 },
        },
        hard_gates: { acl_filter_enabled: true, no_answer_enabled: true },
        knowledge: [
          {
            acl_required: true,
            dataset_count: 2,
            display_name: 'Enterprise KB Fixed',
            document_count: 12,
            enabled: true,
            knowledge_id: 'kb_fixed',
            project: 'biao',
            provider: 'mock-rag',
            status: 'ready',
          },
        ],
        online_metrics: {
          metrics: { no_answer_rate: 0, query_count: 9 },
          rates: { grounded_answer_rate: 1 },
        },
        ops: {
          datasets: [{ dataset_id: 'dataset_fixed_001', status: 'ready' }],
          index_jobs: [{ job_id: 'index_job_fixed_001', status: 'succeeded' }],
          summary: { ready: 1 },
        },
        providers: [
          {
            api_key_present: true,
            endpoint: 'https://rag.internal.example',
            endpoint_allowlisted: true,
            name: 'mock-rag',
            production_answering: true,
            state: 'ready',
          },
        ],
        rollout: {
          active_scope: { knowledge_ids: ['kb_fixed'], projects: ['biao'] },
          approved_count: 1,
          requirements: { approval_required: true },
        },
        runtime: { status: 'ready' },
      },
    };
    if (options.overviewMode === 'noTelemetry') {
      response.data.online_metrics = {
        metrics: {},
        rates: {},
        window: { status: 'no_telemetry' },
      };
      response.data.online_metrics_coverage = 'no_telemetry:fixture_missing_samples';
    }
    return response;
  }
  if (path === '/admin/knowledge/registry') {
    return {
      scope: exactScope,
      data: [
        {
          display_name: 'Enterprise KB Fixed',
          enabled: true,
          eval_status: 'passed',
          knowledge_id: 'kb_fixed',
          lifecycle_status: 'active',
          provider: 'mock-rag',
          runtime_enabled: true,
          rollout_status: 'enabled',
        },
      ],
      summary: { enabled: 1 },
    };
  }
  if (path === '/admin/secrets/status') {
    return {
      data: [
        {
          key_path: 'openai.api_key',
          present: true,
          preview: 'sk-***fixed',
          ref: 'secret://openai/api_key',
          scheme: 'secretref',
          source: 'vault',
        },
        {
          key_path: 'feishu.signing_secret',
          present: false,
          preview: 'missing',
          ref: 'secret://feishu/signing_secret',
          scheme: 'secretref',
          source: 'vault',
        },
      ],
      summary: { missing: 1, resolved: 1 },
    };
  }
  if (path === '/memories') {
    return {
      data: [
        {
          content_included: false,
          id: 7001,
          name: 'Memory #7001',
          profile_key: 'default',
          project: 'biao',
          recall_count: 3,
          sensitivity: 'internal',
          source_run_id: 'run_fixed_001',
          status: 'approved',
          type: 'user',
          updated_at: FIXED_TIME,
          user_id: 'operator-a',
        },
      ],
      summary: { approved: 1 },
    };
  }
  if (path === '/admin/memories/review') {
    return {
      data: [
        {
          content_included: false,
          id: 7002,
          name: 'Memory #7002',
          profile_key: 'default',
          project: 'biao',
          sensitivity: 'internal',
          source_run_id: 'run_fixed_001',
          status: 'pending_review',
          type: 'user',
          updated_at: FIXED_TIME,
          user_id: 'operator-a',
        },
      ],
      summary: { pending_review: 1 },
    };
  }
  if (path === '/admin/config/migration/status') {
    return {
      data: {
        domains: {
          rag_policy: {
            active_version: 2,
            approved_count: 1,
            bootstrap_fallback: false,
            file_vs_active_diff: { count: 1, hash: 'config_diff_hash_001' },
            latest_version: 3,
            proposed_count: 1,
            schema_version: 'p1h.config-domain.v1',
            version_count: 3,
            versions: [
              { status: 'applied', version: 2 },
              { status: 'proposed', version: 3 },
            ],
          },
        },
        summary: { diff_count: 1, proposed: 1 },
      },
    };
  }
  if (path === '/admin/config/migration/diff') {
    return {
      data: {
        diff: { changed_files: ['rag_policy.yaml'], count: 1 },
        domain: 'rag_policy',
        payload_hash: 'config_diff_hash_001',
        status: 'proposed',
        version: 3,
      },
    };
  }
  if (path === '/admin/doctor/status') {
    return {
      data: {
        findings: [
          {
            action: 'Configure secret://feishu/signing_secret before IM rollout.',
            code: 'secret_missing',
            detail: 'SecretRef missing in governance fixture',
            severity: 'high',
            title: 'SecretRef missing',
            view: 'secrets',
          },
        ],
        ok: false,
        schema_version: 'p1h-1.doctor.v1',
        sections: { readiness: { ok: false } },
        summary: {
          config_diff_count: 1,
          rag_decision: 'ready',
          secret_missing: 1,
        },
      },
    };
  }
  if (path === '/admin/usage') {
    return {
      data: {
        payload_included: false,
        schema_version: 'p1h-2.usage-ledger.v1',
        secret_included: false,
        summary: {
          cost_usd: 1.23,
          ledger_row_count: 4,
          total_tokens: 1200,
        },
      },
    };
  }
  if (path === '/admin/backup/status') {
    return {
      data: {
        integrity: {
          checks: [
            {
              ok: true,
              path: 'D:/vango/vangoagent/data/superagent.db',
              status: 'ok',
            },
          ],
          ok: true,
          schema_version: 'p1h-2.backup-integrity.v1',
        },
        last_report: { generated_at: FIXED_TIME },
        pg: { dsn_present: true },
        schema_version: 'p1h-2.backup-restore.v1',
        secret_included: false,
      },
    };
  }
  if (path === '/admin/retention/checkpoint') {
    return {
      data: {
        latest_checkpoint: {
          checkpoint_hash: 'retention_hash_fixed_001',
          run_events: { event_count: 8 },
        },
        mode: 'checkpoint_only_no_delete',
        schema_version: 'p1h-2.retention-status.v1',
      },
    };
  }
  if (path === '/admin/runs') {
    return {
      data: [
        {
          agent_profile: 'default',
          event_count: 3,
          last_event_hash: 'event_hash_fixed_003',
          last_event_type: 'tool_result',
          run_id: 'run_fixed_001',
          status: 'succeeded',
          thread_id: 'thread_fixed_001',
          trace_id: 'trace_fixed_001',
          updated_at: FIXED_TIME,
          user_id: 'operator-a',
        },
      ],
      summary: { succeeded: 1 },
    };
  }
  if (path.startsWith('/runs/') && path.endsWith('/events')) {
    return {
      data: [
        {
          created_at: FIXED_TIME,
          event_id: 'event_fixed_001',
          event_type: 'approval_requested',
          seq: 1,
          run_id: 'run_fixed_001',
          thread_id: 'thread_fixed_001',
          trace_id: 'trace_fixed_001',
          user_id: 'operator-a',
        },
        {
          created_at: FIXED_TIME,
          event_id: 'event_fixed_002',
          event_type: 'tool_result',
          payload: { content_included: false, preview: 'redacted' },
          seq: 2,
          run_id: 'run_fixed_001',
          thread_id: 'thread_fixed_001',
          trace_id: 'trace_fixed_001',
          user_id: 'operator-a',
        },
      ],
    };
  }
  if (path.startsWith('/runs/') && path.endsWith('/evidence')) {
    return {
      data: {
        audit_anchor: { audit_hash: 'audit_hash_fixed_001' },
        content_included: false,
        event_hashes: ['event_hash_fixed_001', 'event_hash_fixed_002'],
        evidence_hash: 'evidence_hash_fixed_001',
        generated_at: FIXED_TIME,
        rag_evidence_package: {
          hard_rules: { content_included: false, secret_included: false },
        },
        run: { run_id: 'run_fixed_001' },
        schema_version: 'run-evidence.v1',
        secret_included: false,
        summary: { family_counts: { governance: 1, tool: 1 } },
      },
    };
  }
  return { data: [], summary: {} };
}

test('superagent chat route renders or reaches login gate', async ({ page }) => {
  // Phase 0 脱壳：/superagent/chat 重定向到全屏裸路由 /agent/:project
  await page.goto('/superagent/chat');
  await expectNoClientCrash(page);
  await expect(page).toHaveURL(/\/(agent\/|auth\/login)/);
});

test('superagent control route renders or reaches login gate', async ({ page }) => {
  await page.goto('/superagent/control');
  await expectNoClientCrash(page);
  await expect(page).toHaveURL(/\/(superagent\/control|auth\/login)/);
});

test('superagent control legacy view query redirects to route path', async ({ page }) => {
  await installSuperAgentControlFixture(page);
  await page.goto('/superagent/control?view=im&project=biao');
  await expectNoClientCrash(page);
  await expect(page).toHaveURL(/\/superagent\/control\/governance\/im\?project=biao/);
});

test('superagent control overview keeps large governance lists lazy', async ({ page }) => {
  const adminRequests: URL[] = [];
  const approvalSummaryRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname === '/v1/admin/approvals' &&
      url.searchParams.get('limit') === '1'
    );
  });
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/v1/admin/')) adminRequests.push(url);
  });
  await installSuperAgentControlFixture(page);
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  await approvalSummaryRequest;
  await page.waitForLoadState('networkidle');

  expect(
    adminRequests.some((url) => url.pathname === '/v1/admin/automation/status'),
  ).toBe(false);
  expect(
    adminRequests.some((url) => url.pathname === '/v1/admin/im/status'),
  ).toBe(false);
});

test('superagent control approvals uses latest-window limit', async ({ page }) => {
  await installSuperAgentControlFixture(page);
  const latestWindowRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname === '/v1/admin/approvals' &&
      url.searchParams.get('limit') === '100'
    );
  });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.approvals}?project=biao`);
  await expectNoClientCrash(page);
  await latestWindowRequest;
});

test('superagent control exposes keyboard-focusable named refresh action', async ({ page }) => {
  await installSuperAgentControlFixture(page);
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  const refreshButton = page.getByLabel('刷新 SuperAgent 控制台');
  await expect(refreshButton).toBeVisible();
  await refreshButton.focus();
  await expect(refreshButton).toBeFocused();
});

test('superagent control overview reports empty instead of green zero', async ({ page }) => {
  await installSuperAgentControlFixture(page, { overviewMode: 'empty' });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByTestId('control-overview-truth-state')).toHaveText(/empty/);
});

test('superagent control overview reports no telemetry instead of zero', async ({ page }) => {
  await installSuperAgentControlFixture(page, { overviewMode: 'noTelemetry' });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByTestId('control-overview-truth-state')).toHaveText(/no_telemetry/);
});

test('superagent control overview reports error when scoped APIs all fail', async ({ page }) => {
  await installSuperAgentControlFixture(page, { overviewMode: 'error' });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByTestId('control-overview-truth-state')).toHaveText(/error/);
});

test('superagent control overview passes axe accessibility scan', async ({ page }) => {
  test.setTimeout(60_000);
  await installSuperAgentControlFixture(page);
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByRole('heading', { name: 'SuperAgent 控制台' })).toBeVisible();
  await expect(page.getByText('运行总览').first()).toBeVisible();

  const results = await new AxeBuilder({ page })
    .include('main')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();

  expect(results.violations, formatAxeViolations(results.violations)).toEqual([]);
});

test('superagent control ignores stale overview responses across 20 rapid profile switches', async ({ page }) => {
  const controlComponentWarnings: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'warning' && message.text().includes('Failed to resolve component')) {
      controlComponentWarnings.push(message.text());
    }
  });
  await installSuperAgentControlFixture(page, { scopeRace: true });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expect(page.locator('html')).toHaveAttribute('data-vango-app-version', '5.7.0');
  await expectNoClientCrash(page);
  const profile = page.locator('.sa-control__profile select');
  for (let index = 0; index < 20; index += 1) {
    await profile.selectOption(index % 2 === 0 ? 'default' : 'strict');
  }
  await profile.selectOption('strict');
  const appliedScope = page.getByTestId('control-overview-applied-scope');
  await expect(appliedScope).toHaveText(/biao\/strict/);
  await page.waitForTimeout(300);
  await expect(appliedScope).toHaveText(/biao\/strict/);
  expect(controlComponentWarnings).toEqual([]);
  await expectNoClientCrash(page);
});

test('superagent control ignores stale overview responses across 20 rapid project switches', async ({ page }) => {
  const controlComponentWarnings: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'warning' && message.text().includes('Failed to resolve component')) {
      controlComponentWarnings.push(message.text());
    }
  });
  await installSuperAgentControlFixture(page, { projectRace: true });
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.overview}?project=biao`);
  await expect(page.locator('html')).toHaveAttribute('data-vango-app-version', '5.7.0');
  await expectNoClientCrash(page);
  const appliedScope = page.getByTestId('control-overview-applied-scope');
  await expect(appliedScope).toHaveText(/biao\/default/);

  for (let index = 0; index < 20; index += 1) {
    const project = index % 2 === 0 ? 'biao' : 'yanchang';
    await replaceControlProjectRoute(page, project);
  }
  await replaceControlProjectRoute(page, 'yanchang');

  await expect(appliedScope).toHaveText(/yanchang\/default/);
  await page.waitForTimeout(300);
  await expect(appliedScope).toHaveText(/yanchang\/default/);
  expect(controlComponentWarnings).toEqual([]);
  await expectNoClientCrash(page);
});

test('superagent control governance tables expose automation and im paths', async ({ page }) => {
  const dialogs: string[] = [];
  page.on('dialog', async (dialog) => {
    dialogs.push(dialog.message());
    await dialog.dismiss();
  });
  await installSuperAgentControlFixture(page);
  await page.goto(`${CONTROL_SCREENSHOT_PATHS.automation}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByText('自动化任务').first()).toBeVisible();
  await expect(page.getByText('Webhook 映射').first()).toBeVisible();
  await expect(page.getByText('自动化运行').first()).toBeVisible();
  await page.getByPlaceholder('搜索任务、Webhook、运行 ID').fill('job_fixed_001');
  await expect(page.getByText('job_fixe').first()).toBeVisible();
  await page.getByRole('button', { name: /全部熔断/ }).click();
  expect(dialogs).toEqual([]);
  await expect(page.getByTestId('governance-action-modal')).toBeVisible();
  await expect(page.getByText('高风险治理动作')).toBeVisible();
  await page.getByLabel('治理原因').fill('e2e governance reason');
  await page.getByRole('button', { name: /取\s*消/ }).click();
  await expect(page.getByTestId('governance-action-modal')).toBeHidden();
  await page.getByText('详情').first().click();
  await expect(page.getByTestId('governance-detail-drawer')).toBeVisible();
  await page.getByRole('tab', { name: '证据' }).click();
  await expect(page.getByText('仅脱敏预览')).toBeVisible();

  await page.goto(`${CONTROL_SCREENSHOT_PATHS.im}?project=biao`);
  await expectNoClientCrash(page);
  await expect(page.getByText('IM 通道').first()).toBeVisible();
  await expect(page.getByText('IM 派发队列').first()).toBeVisible();
  await expect(page.getByText('IM 投递回执').first()).toBeVisible();
  await page.getByPlaceholder('搜索通道、用户、事件、运行 ID').fill('evt_fixed_001');
  await expect(page.getByText('evt_fixe').first()).toBeVisible();
});

test('superagent control runtime asset tables expose drilldown paths', async ({ page }) => {
  test.setTimeout(60_000);
  await installSuperAgentControlFixture(page);
  await page.goto('/superagent/control/assets/profiles?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('Agent 配置').first()).toBeVisible();
  await page.getByPlaceholder('搜索 Agent 配置、模型、数据域').fill('默认');
  await expect(page.getByRole('row', { name: /默认 Agent default/ })).toBeVisible();

  await page.goto('/superagent/control/assets/tools?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('工具目录').first()).toBeVisible();
  await page.getByPlaceholder('搜索工具、权限码、技能、MCP').fill('plan_submit');
  await expect(page.getByText('计划提交').first()).toBeVisible();
  await page.getByText('详情').first().click();
  await expect(page.getByTestId('governance-detail-drawer')).toBeVisible();
  await expect(page.getByText('工具详情')).toBeVisible();

  await page.goto('/superagent/control/assets/mcp?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('MCP 服务').first()).toBeVisible();
  await expect(page.getByText('MCP 工具门禁').first()).toBeVisible();
  await page.getByPlaceholder('搜索 MCP 服务、工具、错误').fill('mock-mcp');
  await expect(page.getByText('mock-mcp').first()).toBeVisible();
  await page.getByRole('button', { name: '熔断' }).first().click();
  await expect(page.getByTestId('governance-action-modal')).toBeVisible();
  await expect(page.getByText('确认 MCP 运行时熔断操作')).toBeVisible();
  await page.getByRole('button', { name: /取\s*消/ }).click();

  const skillsLoaded = Promise.all([
    page.waitForResponse((response) => new URL(response.url()).pathname === '/v1/extensions/packages'),
    page.waitForResponse((response) => new URL(response.url()).pathname === '/v1/extensions/skills'),
    page.waitForResponse((response) => new URL(response.url()).pathname === '/v1/admin/skills/proposals'),
  ]);
  await page.goto('/superagent/control/assets/skills?project=biao');
  await skillsLoaded;
  await expectNoClientCrash(page);
  await expect(page.getByText('技能提案队列').first()).toBeVisible();
  await expect(page.getByText('扩展包').first()).toBeVisible();
  await expect(page.getByText('技能').first()).toBeVisible();
  await page.getByPlaceholder('搜索技能、扩展包、提案 ID').fill('plan_skill');
  await expect(page.getByText('计划技能').first()).toBeVisible();
  await page.getByRole('button', { name: '差异' }).first().click();
  await expect(page.getByText('提案差异', { exact: true })).toBeVisible();
  await expect(page.getByText('包含内容：否')).toBeVisible();
});

test('superagent control knowledge ops tables expose governance evidence paths', async ({ page }) => {
  test.setTimeout(60_000);
  await installSuperAgentControlFixture(page);

  await page.goto('/superagent/control/knowledge/memory?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('Memory #7002').first()).toBeVisible();
  await expect(page.getByText('Memory #7001').first()).toBeVisible();

  await page.goto('/superagent/control/governance/secrets?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('secret://openai/api_key').first()).toBeVisible();
  await expect(page.getByText('secret://feishu/signing_secret').first()).toBeVisible();

  await page.goto('/superagent/control/knowledge/rag?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('mock-rag').first()).toBeVisible();
  await expect(page.getByText('Enterprise KB Fixed').first()).toBeVisible();
  await expect(page.getByText('kb_fixed').first()).toBeVisible();

  await page.goto('/superagent/control/governance/config?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('rag_policy').first()).toBeVisible();
  const configRow = page.getByRole('row', { name: /rag_policy/ }).first();
  await configRow.getByRole('button').nth(1).click();
  await expect(page.getByTestId('governance-detail-drawer')).toBeVisible();
  await expect(page.getByText('config_diff_hash_001').first()).toBeVisible();

  await page.goto('/superagent/control/cockpit/ops?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('D:/vango/vangoagent/data/superagent.db').first()).toBeVisible();

  await page.goto('/superagent/control/cockpit/doctor?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('SecretRef missing').first()).toBeVisible();
  const doctorRow = page.getByRole('row', { name: /SecretRef missing/ }).first();
  await doctorRow.getByRole('button').nth(1).click();
  await expect(page).toHaveURL(/\/superagent\/control\/governance\/secrets\?project=biao/);
});

test('superagent control run troubleshooting exposes event and evidence drawers', async ({ page }) => {
  test.setTimeout(60_000);
  await installSuperAgentControlFixture(page);

  await page.goto('/superagent/control/cockpit/runs?project=biao');
  await expectNoClientCrash(page);
  await expect(page.getByText('run_fixe').first()).toBeVisible();

  await page.locator('.vxe-table--fixed-right-wrapper').first().locator('button').nth(1).click();
  await expect(page.getByText('tool_result').first()).toBeVisible();
  expect(new URL(page.url()).searchParams.get('drawer')).toBe('run');
  expect(new URL(page.url()).searchParams.get('id')).toBe('run_fixed_001');

  await page.goto('/superagent/control/cockpit/runs?project=biao&drawer=event&id=event_fixed_002&run_id=run_fixed_001&tab=event');
  await expect(page.getByTestId('governance-detail-drawer')).toBeVisible();
  expect(new URL(page.url()).searchParams.get('drawer')).toBe('event');
  expect(new URL(page.url()).searchParams.get('id')).toBe('event_fixed_002');

  await page.goto('/superagent/control/cockpit/runs?project=biao');
  await page.locator('.vxe-table--fixed-right-wrapper').first().locator('button').nth(2).click();
  await expect(page.getByText('evidence_hash_fixed_001').first()).toBeVisible();
  expect(new URL(page.url()).searchParams.get('drawer')).toBe('evidence');
  expect(new URL(page.url()).searchParams.get('id')).toBe('run_fixed_001');
  expect(new URL(page.url()).searchParams.get('tab')).toBe('evidence');

  await page.goto('/superagent/control/cockpit/runs?project=biao&drawer=evidence&id=run_fixed_001&tab=evidence');
  await expectNoClientCrash(page);
  await expect(page.getByTestId('governance-detail-drawer')).toBeVisible();
  await expect(page.getByText('audit_hash_fixed_001').first()).toBeVisible();
});

for (const view of [
  'mcp',
  'skills',
  'memory',
  'automation',
  'approvals',
  'budget',
  'secrets',
  'rag',
  'runs',
  'ops',
  'config',
  'doctor',
]) {
  test(`superagent control deep link ${view} is not blank`, async ({ page }) => {
    await page.goto(`/superagent/control?view=${view}`);
    await expectNoClientCrash(page);
    await expect(page).toHaveURL(/\/(superagent\/control|auth\/login)/);
  });
}

for (const viewport of [
  { height: 1000, name: 'desktop', width: 1440 },
  { height: 768, name: 'tablet', width: 1024 },
  { height: 844, name: 'mobile', width: 390 },
]) {
  for (const view of ['overview', 'automation', 'im', 'runs', 'approvals', 'rag'] as const) {
    test(`superagent control screenshot ${view} ${viewport.name}`, async ({ page }) => {
      test.setTimeout(60_000);
      await installSuperAgentControlFixture(page);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.goto(`${CONTROL_SCREENSHOT_PATHS[view]}?project=biao`);
      await expectNoClientCrash(page);
      await expect(page.getByRole('heading', { name: 'SuperAgent 控制台' })).toBeVisible();
      await expect(page.getByText(CONTROL_SCREENSHOT_READY_TEXT[view]).first()).toBeVisible();
      await page.waitForTimeout(500);
      await expect(page).toHaveScreenshot(`superagent-control-${view}-${viewport.name}.png`, {
        animations: 'disabled',
        fullPage: false,
        mask: [page.getByTestId('control-last-refresh')],
        maxDiffPixelRatio: 0.005,
      });
    });
  }
}

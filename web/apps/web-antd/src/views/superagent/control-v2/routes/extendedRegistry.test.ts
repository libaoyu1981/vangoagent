import { describe, expect, it } from 'vitest';

import {
  CONTROL_V2_EXTENDED_NAV_SECTIONS,
  CONTROL_V2_EXTENDED_ROUTE_RECORDS,
  CONTROL_V2_EXTENDED_VIEWS,
} from './extendedRegistry';

const EXPECTED_VIEWS = [
  'alerts',
  'datasets',
  'experiments',
  'online-evaluators',
  'deployments',
  'endpoints',
  'canary',
  'recovery',
];

describe('control-v2 extended registry (P23–P26 project views)', () => {
  it('registers exactly the 8 extended views', () => {
    expect(CONTROL_V2_EXTENDED_ROUTE_RECORDS).toHaveLength(8);
    expect(new Set(CONTROL_V2_EXTENDED_VIEWS)).toEqual(new Set(EXPECTED_VIEWS));
  });

  it('has unique route names and unique path suffixes', () => {
    const names = CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => record.name);
    const paths = CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => record.pathSuffix);
    expect(new Set(names).size).toBe(names.length);
    expect(new Set(paths).size).toBe(paths.length);
  });

  it('generates route names from the registry (no hand-authored names)', () => {
    const byView = Object.fromEntries(
      CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => [record.meta.extendedView, record.name]),
    );
    expect(byView.alerts).toBe('SuperAgentControlObserveAlerts');
    expect(byView.datasets).toBe('SuperAgentControlEvaluateDatasets');
    expect(byView['online-evaluators']).toBe('SuperAgentControlEvaluateOnlineEvaluators');
    expect(byView.recovery).toBe('SuperAgentControlReleaseRecovery');
  });

  it('carries extended meta with a truthful pending batch and a lazy loader', () => {
    for (const record of CONTROL_V2_EXTENDED_ROUTE_RECORDS) {
      expect(record.meta.controlV2Extended).toBe(true);
      expect(record.meta.title).toBeTruthy();
      expect(record.meta.pendingBatch).toMatch(/^P2[3-6]$/);
      expect(typeof record.loader).toBe('function');
      expect(record.pathSuffix).toBe(`${record.meta.extendedSection}/${record.meta.extendedView}`);
    }
  });

  it('nav sections cover every registered view exactly once with registry route names', () => {
    const navViews = CONTROL_V2_EXTENDED_NAV_SECTIONS.flatMap((section) =>
      section.views.map((view) => view.key),
    );
    expect(new Set(navViews)).toEqual(new Set(CONTROL_V2_EXTENDED_VIEWS));
    expect(navViews).toHaveLength(CONTROL_V2_EXTENDED_ROUTE_RECORDS.length);

    const recordNames = new Set(CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => record.name));
    for (const section of CONTROL_V2_EXTENDED_NAV_SECTIONS) {
      for (const view of section.views) {
        expect(recordNames.has(view.name)).toBe(true);
      }
    }
  });
});

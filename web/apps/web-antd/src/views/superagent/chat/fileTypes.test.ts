import { describe, expect, it } from 'vitest';

import { artifactPreviewUrl, artifactToAgentFile, pendingUploadToAgentFile } from './fileTypes';

describe('fileTypes', () => {
  it('maps a declared artifact to an agent file without losing download behavior', () => {
    const file = artifactToAgentFile({
      artifact_id: 'artifact-1',
      download_url: '/v1/skill-artifacts/download?run_id=run-1&skill=demo&path=exports%2Freport.xlsx',
      kind: 'xlsx',
      name: 'report.xlsx',
      path: 'exports/report.xlsx',
      size: 1024,
      skill: 'demo',
    });

    expect(file.source).toBe('artifact');
    expect(file.downloadable).toBe(true);
    expect(file.previewable).toBe(true);
    expect(file.sourceRunId).toBe('run-1');
    expect(file.sourceSkill).toBe('demo');
    expect(file.artifactPath).toBe('exports/report.xlsx');
    expect(file.artifact?.download_url).toContain('/v1/skill-artifacts/download');
    expect(artifactPreviewUrl(file, 'baixingle')).toBe(
      '/v1/file-preview/artifact?path=exports%2Freport.xlsx&run_id=run-1&skill=demo&project=baixingle',
    );
  });

  it('marks non-persisted composer uploads as non-previewable', () => {
    const file = pendingUploadToAgentFile({ chars: 120, name: 'input.csv' });

    expect(file.source).toBe('conversation_upload');
    expect(file.downloadable).toBe(false);
    expect(file.previewable).toBe(false);
    expect(file.status).toBe('pending');
  });
});

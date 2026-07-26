import { afterEach, describe, expect, it, vi } from 'vitest';

import { downloadArtifactBlob } from './artifactDownload';

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('downloadArtifactBlob', () => {
  it('downloads a declared artifact through fetch blob and anchor click', async () => {
    const fetcher = vi.fn(async () =>
      new Response(new Blob(['artifact-bytes']), { status: 200 }),
    );
    const urlApi = {
      createObjectURL: vi.fn(() => 'blob:vango-artifact'),
      revokeObjectURL: vi.fn(),
    } as unknown as typeof URL;
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => {});
    const setTimeoutFn = vi.fn((fn: TimerHandler) => {
      if (typeof fn === 'function') fn();
      return 1 as unknown as ReturnType<typeof setTimeout>;
    });

    const result = await downloadArtifactBlob({
      artifact: {
        download_url: '/v1/skill-artifacts/download?run_id=run-1&skill=demo&path=report.xlsx',
        name: 'report.xlsx',
        path: '导出结果/report.xlsx',
        skill: 'demo',
      },
      fetcher,
      profileKey: 'baixingle',
      project: 'baixingle',
      setTimeoutFn,
      urlApi,
    });

    expect(result).toEqual({ filename: 'report.xlsx', ok: true, status: 200 });
    expect(fetcher).toHaveBeenCalledWith(
      '/v1/skill-artifacts/download?run_id=run-1&skill=demo&path=report.xlsx',
      {
        headers: {
          'X-Vango-Agent-Profile': 'baixingle',
          'X-Vango-Project': 'baixingle',
        },
      },
    );
    expect(urlApi.createObjectURL).toHaveBeenCalledOnce();
    expect(click).toHaveBeenCalledOnce();
    expect(document.body.querySelector('a')).toBeNull();
    expect(urlApi.revokeObjectURL).toHaveBeenCalledWith('blob:vango-artifact');
  });

  it('returns API error detail without creating a blob download', async () => {
    const fetcher = vi.fn(async () =>
      new Response(JSON.stringify({ detail: 'artifact_not_declared' }), {
        headers: { 'Content-Type': 'application/json' },
        status: 404,
      }),
    );
    const urlApi = {
      createObjectURL: vi.fn(),
      revokeObjectURL: vi.fn(),
    } as unknown as typeof URL;

    const result = await downloadArtifactBlob({
      artifact: {
        download_url: '/v1/skill-artifacts/download?run_id=run-1&skill=demo&path=missing.xlsx',
        name: 'missing.xlsx',
        path: '导出结果/missing.xlsx',
        skill: 'demo',
      },
      fetcher,
      project: 'baixingle',
      urlApi,
    });

    expect(result).toEqual({
      detail: 'artifact_not_declared',
      ok: false,
      status: 404,
    });
    expect(urlApi.createObjectURL).not.toHaveBeenCalled();
  });
});

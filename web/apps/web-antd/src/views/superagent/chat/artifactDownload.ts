import type { FileArtifact } from './types';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;
type SetTimeoutFn = (handler: TimerHandler, timeout?: number) => unknown;

interface DownloadArtifactBlobOptions {
  artifact: FileArtifact;
  documentRef?: Document;
  fetcher: Fetcher;
  profileKey?: string;
  project: string;
  setTimeoutFn?: SetTimeoutFn;
  urlApi?: typeof URL;
}

export interface DownloadArtifactBlobResult {
  detail?: string;
  filename?: string;
  ok: boolean;
  status?: number;
}

export async function downloadArtifactBlob({
  artifact,
  documentRef = document,
  fetcher,
  profileKey = '',
  project,
  setTimeoutFn = setTimeout,
  urlApi = URL,
}: DownloadArtifactBlobOptions): Promise<DownloadArtifactBlobResult> {
  const url = artifact.downloadUrl || artifact.download_url;
  if (!url) return { detail: 'missing_download_url', ok: false };

  const response = await fetcher(url, {
    headers: {
      'X-Vango-Project': project,
      ...(profileKey ? { 'X-Vango-Agent-Profile': profileKey } : {}),
    },
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = await response.clone().json();
      detail = data.detail || detail;
    } catch {
      // keep HTTP status detail
    }
    return { detail, ok: false, status: response.status };
  }

  const blob = await response.blob();
  const objectUrl = urlApi.createObjectURL(blob);
  const anchor = documentRef.createElement('a');
  anchor.href = objectUrl;
  anchor.download = artifact.name || 'artifact';
  documentRef.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeoutFn(() => urlApi.revokeObjectURL(objectUrl), 10_000);
  return { filename: anchor.download, ok: true, status: response.status };
}

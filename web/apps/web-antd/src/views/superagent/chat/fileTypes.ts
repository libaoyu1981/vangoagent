import type { AgentFileRef, FileArtifact } from './types';

export interface PendingUploadRef {
  chars?: number;
  name: string;
}

export function fileExt(nameOrPath = '') {
  const clean = String(nameOrPath || '').split('?')[0] || '';
  const dot = clean.lastIndexOf('.');
  return dot >= 0 ? clean.slice(dot).toLowerCase() : '';
}

export function fileKind(nameOrPath = '') {
  return fileExt(nameOrPath).replace(/^\./, '');
}

export function fileIcon(file: Pick<AgentFileRef, 'ext' | 'name'>) {
  const kind = String(file.ext || fileKind(file.name)).replace(/^\./, '').toLowerCase();
  if (['csv', 'xls', 'xlsx'].includes(kind)) return 'lucide:file-spreadsheet';
  if (kind === 'pdf') return 'lucide:file-text';
  if (['gif', 'jpeg', 'jpg', 'png', 'webp'].includes(kind)) return 'lucide:file-image';
  if (kind === 'zip') return 'lucide:file-archive';
  if (['json', 'log', 'md', 'txt'].includes(kind)) return 'lucide:file-type-2';
  return 'lucide:file';
}

export function formatBytes(value?: number) {
  const size = Number(value || 0);
  if (!Number.isFinite(size) || size <= 0) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`;
  return `${(size / 1024 / 1024 / 1024).toFixed(1)} GB`;
}

export function artifactToAgentFile(
  artifact: FileArtifact,
  index = 0,
  sourceMessageId = '',
): AgentFileRef {
  const downloadUrl = artifact.downloadUrl || artifact.download_url || '';
  const params = parseUrlParams(downloadUrl);
  const artifactPath = normalizePath(artifact.path || params.path || artifact.name);
  const skill = artifact.skill || params.skill || '';
  const runId = params.run_id || params.runId || '';
  const id = artifact.artifact_id || downloadUrl || `${skill}:${artifactPath}:${index}`;
  const name = artifact.name || artifactPath.split('/').pop() || 'artifact';
  const ext = fileExt(name || artifactPath);
  return {
    artifact: { ...artifact, downloadUrl, download_url: downloadUrl },
    artifactPath,
    createdAt: artifact.mtime,
    displayPath: skill ? `artifact://${skill}/${artifactPath}` : `artifact://${artifactPath}`,
    downloadUrl,
    downloadable: !!downloadUrl,
    ext,
    id,
    mimeType: artifact.mimeType || artifact.mime_type,
    name,
    previewable: canPreviewExt(ext) && !!(runId && skill && artifactPath),
    shareable: !!(runId && skill && artifactPath),
    size: artifact.size,
    source: 'artifact',
    sourceMessageId,
    sourceRunId: runId,
    sourceSkill: skill,
    status: downloadUrl ? 'ready' : 'missing_download_url',
  };
}

export function pendingUploadToAgentFile(item: PendingUploadRef, index = 0): AgentFileRef {
  const name = item.name || `upload-${index + 1}`;
  const ext = fileExt(name);
  return {
    displayPath: `upload://current-message/${name}`,
    downloadable: false,
    ext,
    id: `pending-upload:${name}:${index}`,
    name,
    previewable: false,
    shareable: false,
    size: item.chars,
    source: 'conversation_upload',
    status: 'pending',
  };
}

export function canPreviewExt(ext = '') {
  const clean = ext.replace(/^\./, '').toLowerCase();
  return ['csv', 'gif', 'jpeg', 'jpg', 'json', 'log', 'md', 'pdf', 'png', 'txt', 'webp', 'xls', 'xlsx'].includes(clean);
}

export function artifactPreviewUrl(file: AgentFileRef, project: string) {
  if (file.source !== 'artifact' || !file.sourceRunId || !file.sourceSkill || !file.artifactPath) {
    return '';
  }
  const query = new URLSearchParams({
    path: file.artifactPath,
    run_id: file.sourceRunId,
    skill: file.sourceSkill,
  });
  if (project) query.set('project', project);
  return `/v1/file-preview/artifact?${query.toString()}`;
}

function normalizePath(value = '') {
  return String(value || '').replaceAll('\\', '/').replace(/^\/+/, '');
}

function parseUrlParams(value = ''): Record<string, string> {
  if (!value) return {};
  try {
    const url = new URL(value, 'http://vango.local');
    return Object.fromEntries(url.searchParams.entries());
  } catch {
    return {};
  }
}

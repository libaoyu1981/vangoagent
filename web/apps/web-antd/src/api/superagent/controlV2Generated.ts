// P15 generated client boundary proof.
// This file is intentionally not wired into Control UI or Chat.
// It records cursor token pass-through, RFC7807 typed errors, allowed_actions,
// denied_actions, operation replay and public/redacted content DTO boundary.

export interface ResourceScopeDto {
  scope_level: 'platform' | 'tenant' | 'project' | 'agent';
  tenant_id?: string | null;
  project_id?: string | null;
  agent_id?: string | null;
  environment_id?: string | null;
  resource_type?: string | null;
  resource_id?: string | null;
}

export interface Rfc7807Problem {
  type: string;
  title: string;
  status: number;
  detail: string;
  request_id?: string | null;
  trace_id?: string | null;
  contract_version?: string | null;
}

export interface ResourceDto {
  id: string;
  version: number;
  resource_scope: ResourceScopeDto;
  owner: Record<string, string>;
  status: string;
  allowed_actions: string[];
  denied_actions: Record<string, { reason_code: string; display_key: string; params?: Record<string, string> }>;
}

export interface CursorPage<T> {
  items: T[];
  // cursor token pass-through: clients must store and send this string without parsing.
  next_cursor?: string | null;
  has_more: boolean;
  as_of: string;
  resource_scope: ResourceScopeDto;
  sort: string[];
  effective_filters: Record<string, unknown>;
  request_id?: string | null;
  contract_version: string;
}

export interface OperationReplayDto {
  status_code: number;
  replay_kind: 'in_flight' | 'pending' | 'terminal' | 'reconciliation_required';
  location: string;
  retry_after?: number | null;
  operation: Record<string, unknown>;
}

export interface PublicContentDto {
  content_included: false;
  digest?: string | null;
  classification?: string | null;
  display_key?: string | null;
}

export interface RedactedContentDto extends PublicContentDto {
  redacted: true;
}

export interface Stage1aContractResponse {
  request_id: string;
  trace_id?: string | null;
  resource_scope: ResourceScopeDto;
  version_selector: Record<string, string | null>;
  dto?: ResourceDto | CursorPage<unknown> | OperationReplayDto | PublicContentDto | RedactedContentDto | null;
  problem?: Rfc7807Problem | null;
}

export function isRfc7807Problem(value: unknown): value is Rfc7807Problem {
  return typeof value === 'object' && value !== null && 'status' in value && 'title' in value;
}

export function passThroughCursor(cursor: string | null | undefined): string | null {
  return cursor ?? null;
}

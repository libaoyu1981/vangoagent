import type { ComputedRef, Ref } from 'vue';
import type { AgentFileRef, ChatMsg, FileArtifact } from './types';

import { computed } from 'vue';

import { mergeArtifactList, normalizeArtifactList } from './message';
import { artifactToAgentFile, pendingUploadToAgentFile } from './fileTypes';

export interface PendingComposerFile {
  chars: number;
  name: string;
  text: string;
}

export function useAgentFiles(
  messages: Ref<ChatMsg[]>,
  pending: Ref<PendingComposerFile[]>,
): {
  artifactFiles: ComputedRef<AgentFileRef[]>;
  uploadFiles: ComputedRef<AgentFileRef[]>;
} {
  const artifactFiles = computed(() => {
    let artifacts: FileArtifact[] = [];
    for (const msg of messages.value) {
      const normalized = normalizeArtifactList(msg.tools.flatMap((tool) => tool.artifacts || []));
      artifacts = mergeArtifactList(artifacts, normalized);
    }
    return artifacts.map((artifact, index) => artifactToAgentFile(artifact, index));
  });

  const uploadFiles = computed(() => {
    const sent = messages.value.flatMap((msg) =>
      (msg.attachments || []).map((attachment, index) => ({
        ...pendingUploadToAgentFile(attachment, index),
        displayPath: `upload://conversation/${attachment.name}`,
        id: `message-upload:${msg.id}:${attachment.name}:${index}`,
        status: 'attached',
      })),
    );
    const active = pending.value.map((item, index) => pendingUploadToAgentFile(item, index));
    return [...sent, ...active];
  });

  return {
    artifactFiles,
    uploadFiles,
  };
}

import type { ChatMsg } from './types';

import { ref } from 'vue';
import { describe, expect, it } from 'vitest';

import { useAgentFiles } from './useAgentFiles';

function msg(overrides: Partial<ChatMsg>): ChatMsg {
  return {
    content: '',
    id: 'msg-1',
    role: 'assistant',
    sources: [],
    tools: [],
    ...overrides,
  };
}

describe('useAgentFiles', () => {
  it('aggregates artifacts and uploads for the additive task panel', () => {
    const messages = ref<ChatMsg[]>([
      msg({
        attachments: [{ chars: 42, name: 'input.csv' }],
        id: 'user-1',
        role: 'user',
      }),
      msg({
        id: 'assistant-1',
        tools: [
          {
            artifacts: [
              {
                download_url:
                  '/v1/skill-artifacts/download?run_id=run-1&skill=demo&path=exports%2Freport.xlsx',
                name: 'report.xlsx',
                path: 'exports/report.xlsx',
                skill: 'demo',
              },
            ],
            name: 'run_skill_script',
            status: 'done',
          },
        ],
      }),
    ]);
    const pending = ref([{ chars: 100, name: 'draft.xlsx', text: 'draft' }]);

    const { artifactFiles, uploadFiles } = useAgentFiles(messages, pending);

    expect(artifactFiles.value).toHaveLength(1);
    expect(artifactFiles.value[0]?.downloadUrl).toContain('/v1/skill-artifacts/download');
    expect(artifactFiles.value[0]?.artifact?.download_url).toContain('/v1/skill-artifacts/download');
    expect(uploadFiles.value.map((file) => file.name)).toEqual(['input.csv', 'draft.xlsx']);
    expect(uploadFiles.value.map((file) => file.downloadable)).toEqual([false, false]);
  });
});

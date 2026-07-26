import { h, ref } from 'vue';

import { Input, message, Modal } from 'ant-design-vue';

export interface ActionReasonPromptOptions {
  danger?: boolean;
  placeholder?: string;
}

/**
 * 治理写动作的理由采集弹窗。
 *
 * 理由必填并会进入服务端审计记录,因此不提供任何默认值;
 * 取消或关闭弹窗返回 undefined,调用方必须放弃该动作。
 */
export function promptActionReason(
  label: string,
  options: ActionReasonPromptOptions = {},
): Promise<string | undefined> {
  return new Promise((resolve) => {
    const reason = ref('');
    Modal.confirm({
      cancelText: '取消',
      content: () =>
        h('div', { class: 'control-v2-reason-prompt' }, [
          h(
            'p',
            { style: { margin: '0 0 8px' } },
            '该操作将写入审计记录,请填写真实操作理由。',
          ),
          h(Input.TextArea, {
            'autoSize': { maxRows: 4, minRows: 2 },
            'data-testid': 'control-v2-reason-input',
            'maxlength': 200,
            'onUpdate:value': (value: string) => {
              reason.value = value;
            },
            'placeholder': options.placeholder ?? '请输入操作理由(必填)',
            'value': reason.value,
          }),
        ]),
      okText: '提交',
      okType: options.danger ? 'danger' : 'primary',
      onCancel: () => {
        resolve(undefined);
      },
      onOk: () => {
        const trimmed = reason.value.trim();
        if (!trimmed) {
          message.warning('请输入操作理由');
          throw new Error('action reason required');
        }
        resolve(trimmed);
      },
      title: label,
    });
  });
}

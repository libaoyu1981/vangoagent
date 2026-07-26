type AgentWebMode = 'erp' | 'standalone';

const rawMode = import.meta.env.VITE_AGENT_WEB_MODE;

const agentWebMode: AgentWebMode = rawMode === 'erp' ? 'erp' : 'standalone';
const agentControlPath = '/superagent/control';
const agentChatPath = '/superagent/chat';
const agentHomePath = '/workspace';
const rootRedirectPath = agentHomePath;
const isStandaloneAgentWeb = agentWebMode === 'standalone';

export {
  agentChatPath,
  agentControlPath,
  agentHomePath,
  agentWebMode,
  isStandaloneAgentWeb,
  rootRedirectPath,
};

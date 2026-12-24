// Older installations synced built-in templates into the user's roster.
// Do not advertise these stale copies or remove bindings from saved config.
export function showInRoster(
  name: string,
  agent: { source: string; kiro_agent: string },
  defaultAgent: string,
): boolean {
  return !(agent.source === 'builtin' && name === agent.kiro_agent
    && name !== defaultAgent && /^kiro/i.test(name))
}

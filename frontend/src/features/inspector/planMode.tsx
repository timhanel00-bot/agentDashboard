/** Plan mode: every start of the agent begins in its CLI's own plan mode. An agent's own
 * setting or its preset's; groups, project and dashboard have no default for it. */
import { api, unwrap } from '../../api/client';
import { Checkbox } from '../../ui';

export const PLAN_MODE_HINT =
  'Claude Code, Codex and OpenCode plan first and change nothing until the plan is approved. A CLI without plan mode does not start.';

export function PlanModeField({ checked, onChange }: { checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <>
      <Checkbox label="Start in plan mode" checked={checked} onChange={onChange} />
      <div className="ad-field__hint">{PLAN_MODE_HINT}</div>
    </>
  );
}

/** After a save that changed plan mode: switch the running session; the note to show, or null. */
export async function applyPlan(agentId: string, live: boolean, changed: boolean): Promise<string | null> {
  if (!changed || !live) return null;
  try {
    const result = await unwrap(api.POST('/api/agents/{agent_id}/plan/apply', { params: { path: { agent_id: agentId } } }));
    return result.detail;
  } catch {
    return 'Plan mode applies at the next start.';
  }
}

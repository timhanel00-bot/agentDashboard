/** Subagents (PLAN.md 11.4, WP-H): the `subagent` view opened from a subagent card. */
import { registerView } from '../../app/registry';
import { EmptyState } from '../../ui';
import { wireSubagentEvents } from './store';
import { SubagentView } from './SubagentView';
import './subagents.css';

wireSubagentEvents();

registerView({
  id: 'subagent',
  title: 'Subagent',
  placement: 'fullscreen',
  nav: false,
  component: ({ params }) =>
    params.id ? <SubagentView id={params.id} /> : <EmptyState>No subagent selected.</EmptyState>,
});

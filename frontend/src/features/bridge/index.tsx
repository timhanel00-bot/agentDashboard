/** Bridge feature (WP-E): node fold-out and create-dialog section (PLAN.md 7.2). */
import { registerCreateAgentSection, registerNodeFoldout } from '../../app/registry';
import { BridgeCreateSection } from './BridgeCreateSection';
import { BridgeFoldout } from './BridgeFoldout';
import { wireBridgeEvents } from './store';
import './bridge.css';

wireBridgeEvents();

registerNodeFoldout({ id: 'bridge', title: 'Bridge', order: 50, kinds: ['agent'], component: BridgeFoldout });

registerCreateAgentSection({
  id: 'bridge',
  title: 'Bridge',
  order: 80,
  component: BridgeCreateSection,
  validate: (draft) =>
    (draft.bridge_targets ?? []).length && draft.runtime && draft.runtime !== 'terok'
      ? 'Bridge targets apply to terok agents only.'
      : null,
});

/**
 * Bridge feature (WP-E): node fold-out and create-dialog section (PLAN.md 7.2). The registry of
 * machines and environments is the Compute view (`features/compute`), which keeps the view id
 * `bridges`.
 */
import { registerCreateAgentSection, registerNodeFoldout } from '../../app/registry';
import { BridgeCreateSection } from './BridgeCreateSection';
import { BridgeFoldout } from './BridgeFoldout';
import { wireBridgeEvents } from './store';
import './bridge.css';

wireBridgeEvents();

registerNodeFoldout({ id: 'bridge', title: 'Bridge', order: 50, kinds: ['agent'], component: BridgeFoldout });

registerCreateAgentSection({ id: 'bridge', title: 'Bridge', order: 80, component: BridgeCreateSection });

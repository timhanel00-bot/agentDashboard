/** Bridge feature (WP-E): registry tab, node fold-out and create-dialog section (PLAN.md 7.2). */
import { registerCreateAgentSection, registerNodeFoldout, registerView } from '../../app/registry';
import { BridgeCreateSection } from './BridgeCreateSection';
import { BridgeFoldout } from './BridgeFoldout';
import { BridgesView } from './BridgesView';
import { wireBridgeEvents } from './store';
import './bridge.css';

wireBridgeEvents();

registerView({ id: 'bridges', title: 'Bridges', placement: 'drawer', order: 55, component: BridgesView });

registerNodeFoldout({ id: 'bridge', title: 'Bridge', order: 50, kinds: ['agent'], component: BridgeFoldout });

registerCreateAgentSection({ id: 'bridge', title: 'Bridge', order: 80, component: BridgeCreateSection });

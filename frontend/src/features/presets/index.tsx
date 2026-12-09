/**
 * Presets feature (WP-D): a view that explains the preset roles and capabilities and shows the
 * control audit log. The palette itself is WP-A's; `useCapabilities` serves the capabilities
 * editor in the agent settings.
 */
import { registerView } from '../../app/registry';
import { PresetsView } from './PresetsView';
import './presets.css';

export { presetsApi, useCapabilities } from './api';

registerView({ id: 'presets', title: 'Roles', placement: 'drawer', order: 60, component: PresetsView });

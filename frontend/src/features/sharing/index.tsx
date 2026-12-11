/**
 * Sharing host files by level, with bundles (WP-G2, PLAN.md 11.7): the Files view, the `share`
 * view (drops, bundles, paths), the "File bundles" palette section, the create-dialog section and
 * the inspector tab "Shared".
 */
import { registerCreateAgentSection, registerInspectorTab, registerPaletteSection, registerView } from '../../app/registry';
import { wireSharingEvents } from './api';
import { BundleCreateSection } from './BundleCreateSection';
import { BundlePalette } from './BundlePalette';
import { FilesView } from './FilesView';
import { SharedTab } from './SharedTab';
import { ShareView } from './ShareView';
import './sharing.css';

wireSharingEvents();

registerView({ id: 'sharing', title: 'Files', placement: 'drawer', order: 55, component: FilesView });
registerView({ id: 'share', title: 'Share files', placement: 'drawer', nav: false, component: ShareView });
registerPaletteSection({ id: 'bundles', title: 'File bundles', order: 20, component: BundlePalette });
registerCreateAgentSection({ id: 'bundles', title: 'File bundles', order: 60, presets: true, component: BundleCreateSection });
registerInspectorTab({ id: 'shared', title: 'Shared', order: 61, kinds: ['agent', 'group'], component: SharedTab });

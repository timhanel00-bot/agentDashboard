/** Files feature (WP-E): inspector tab "Copied in" and the `embed` view the canvas opens on drop. */
import { registerInspectorTab, registerView } from '../../app/registry';
import { EmbedView } from './EmbedView';
import { FilesTab } from './FilesTab';
import './files.css';

registerInspectorTab({ id: 'files', title: 'Copied in', order: 60, kinds: ['agent', 'group'], component: FilesTab });

registerView({ id: 'embed', title: 'Copy files and folders in', placement: 'drawer', nav: false, component: EmbedView });

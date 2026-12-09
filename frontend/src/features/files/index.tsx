/** Files feature (WP-E): inspector tab "Files" and the `embed` view the canvas opens on drop. */
import { registerInspectorTab, registerView } from '../../app/registry';
import { EmbedView } from './EmbedView';
import { FilesTab } from './FilesTab';
import './files.css';

registerInspectorTab({ id: 'files', title: 'Files', order: 60, kinds: ['agent', 'group'], component: FilesTab });

registerView({ id: 'embed', title: 'Embed files', placement: 'drawer', nav: false, component: EmbedView });

/**
 * Repositories (WP-R2, PLAN.md 11.10): the Repos view, the inspector tab "Repos" on agents with
 * `repos.manage`, and the Approve / Reject buttons the attention list shows on publish requests
 * (`PublishRequestActions`).
 */
import { registerInspectorTab, registerView } from '../../app/registry';
import { wireReposEvents } from './api';
import { ReposTab, canManageRepos } from './ReposTab';
import { ReposView } from './ReposView';
import '../sharing/sharing.css';
import './repos.css';

wireReposEvents();

registerView({ id: 'repos', title: 'Repos', placement: 'drawer', order: 57, component: ReposView });
registerInspectorTab({ id: 'repos', title: 'Repos', order: 62, kinds: ['agent'], when: canManageRepos, component: ReposTab });

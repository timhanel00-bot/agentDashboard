/** Skills feature (WP-D): the skill repository view and the inspector tab for agents and groups. */
import { registerInspectorTab, registerView } from '../../app/registry';
import { wireSkillEvents } from './api';
import { SkillsTab } from './SkillsTab';
import { SkillsView } from './SkillsView';
import './skills.css';

export { skillsApi, useSkills } from './api';

wireSkillEvents();

registerView({ id: 'skills', title: 'Skills', placement: 'fullscreen', order: 50, component: SkillsView });

registerInspectorTab({ id: 'skills', title: 'Skills', order: 50, kinds: ['agent', 'group'], component: SkillsTab });

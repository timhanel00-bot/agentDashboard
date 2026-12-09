import { registerPaletteSection } from '../../app/registry';
import { AgentPalette } from './Palette';

// Same id as the shell's built-in "Create" section, which this palette supersedes (it keeps
// "New agent" and "New group" and adds presets and drag and drop).
registerPaletteSection({ id: 'create', title: 'Agents', order: 0, component: AgentPalette });

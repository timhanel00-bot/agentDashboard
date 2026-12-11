/**
 * Preset icons by lucide name. A curated map instead of lucide's full icon index keeps the bundle
 * small; names outside the map fall back to a robot. A preset's logo takes the icon's place.
 */
import { useState } from 'react';
import {
  Activity,
  BarChart3,
  Bell,
  BookOpen,
  Bot,
  Brain,
  Bug,
  ClipboardCheck,
  Code,
  Database,
  Eye,
  FlaskConical,
  GitMerge,
  GraduationCap,
  Rocket,
  SearchCheck,
  Server,
  ShieldCheck,
  Cpu,
  Crown,
  FileText,
  Gauge,
  GitBranch,
  GitPullRequest,
  Hammer,
  Wrench,
  Lightbulb,
  ListChecks,
  Megaphone,
  MessageSquare,
  Microscope,
  Network,
  Search,
  Settings,
  Shield,
  Sparkles,
  Terminal,
  Timer,
  Users,
  Workflow,
  Zap,
  type LucideIcon,
} from 'lucide-react';

const ICONS: Record<string, LucideIcon> = {
  activity: Activity,
  'bar-chart': BarChart3,
  'bar-chart-3': BarChart3,
  'chart-bar': BarChart3,
  bell: Bell,
  'book-open': BookOpen,
  bot: Bot,
  brain: Brain,
  bug: Bug,
  'clipboard-check': ClipboardCheck,
  code: Code,
  'code-2': Code,
  database: Database,
  eye: Eye,
  'flask-conical': FlaskConical,
  'git-merge': GitMerge,
  'graduation-cap': GraduationCap,
  rocket: Rocket,
  'search-check': SearchCheck,
  server: Server,
  'shield-check': ShieldCheck,
  cpu: Cpu,
  crown: Crown,
  'file-text': FileText,
  gauge: Gauge,
  'git-branch': GitBranch,
  'git-pull-request': GitPullRequest,
  hammer: Hammer,
  wrench: Wrench,
  lightbulb: Lightbulb,
  'list-checks': ListChecks,
  megaphone: Megaphone,
  'message-square': MessageSquare,
  microscope: Microscope,
  network: Network,
  search: Search,
  settings: Settings,
  shield: Shield,
  sparkles: Sparkles,
  terminal: Terminal,
  timer: Timer,
  users: Users,
  workflow: Workflow,
  zap: Zap,
};

/** The icons to choose from; other names of the same icon are left out. */
export const ICON_NAMES = Object.keys(ICONS).filter((name, i, all) => all.findIndex((n) => ICONS[n] === ICONS[name]) === i);

/** The colours tokens.css has for presets. */
export const COLOUR_NAMES = [
  'slate', 'gray', 'violet', 'purple', 'indigo', 'blue', 'sky', 'cyan', 'teal', 'green', 'emerald', 'lime', 'yellow', 'amber',
  'orange', 'red', 'rose', 'pink',
];

/** Default icons for the built-in presets when a preset does not name one. */
const BY_PRESET: Record<string, LucideIcon> = {
  orchestrator: Network,
  plumber: Wrench,
  'skill-manager': GraduationCap,
  reviewer: SearchCheck,
  'ci-fix': Hammer,
  benchmark: Gauge,
  reporter: Megaphone,
  worker: Code,
};

function normalise(name: string): string {
  return name
    .replace(/([a-z0-9])([A-Z])/g, '$1-$2')
    .replace(/[_\s]+/g, '-')
    .toLowerCase();
}

export function iconFor(name?: string | null, preset?: string | null): LucideIcon {
  return (name && ICONS[normalise(name)]) || (preset && BY_PRESET[preset]) || Bot;
}

export function PresetIcon({
  name,
  preset,
  logo,
  size = 16,
}: {
  name?: string | null;
  preset?: string | null;
  logo?: string | null;
  size?: number;
}) {
  const [broken, setBroken] = useState<string | null>(null);
  const Icon = iconFor(name, preset);
  // Only ever an <img>: there a logo's scripts do not run and it loads nothing else.
  if (logo && logo !== broken)
    return <img className="ad-logo" src={logo} alt="" draggable={false} onError={() => setBroken(logo)} />;
  return <Icon size={size} strokeWidth={1.75} aria-hidden />;
}

/** A preset colour may be a CSS colour or a token name; anything else falls back to the accent. */
export function presetColour(colour?: string | null): string {
  if (!colour) return 'var(--color-accent)';
  if (/^(#[0-9a-f]{3,8}|rgb|hsl|oklch|var\()/i.test(colour)) return colour;
  if (/^[a-z]+$/i.test(colour)) return `var(--preset-${colour.toLowerCase()}, ${colour})`;
  return 'var(--color-accent)';
}

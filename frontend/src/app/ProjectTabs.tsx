/**
 * Projects as tabs (PLAN.md 11.3): one dashboard each, like the tabs of a browser. Click a tab
 * to open it; click the open tab to rename it; drag tabs to reorder; the gear opens the
 * project's settings (runtime, terok project, delete); "+" asks for a name and opens a new, blank
 * project.
 */
import { Plus, Settings } from 'lucide-react';
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { api, unwrap } from '../api/client';
import type { Project, Schemas } from '../api/types';
import { NewProjectDialog } from './NewProjectDialog';
import { useDashboard } from './store';

const TAB_MIME = 'application/x-agentdashboard-project';

export async function createProject(body: Partial<Schemas['ProjectCreate']> = {}): Promise<Project> {
  const project = await unwrap(api.POST('/api/projects', { body }));
  useDashboard.setState((s) => ({
    projects: [...s.projects.filter((p) => p.id !== project.id), project].sort((a, b) => a.order - b.order),
  }));
  await useDashboard.getState().setProject(project.id);
  return project;
}

export async function renameProject(id: string, name: string): Promise<void> {
  const project = await unwrap(
    api.PATCH('/api/projects/{project_id}', { params: { path: { project_id: id } }, body: { name } }),
  );
  useDashboard.setState((s) => ({ projects: s.projects.map((p) => (p.id === id ? project : p)) }));
}

async function moveProject(id: string, before: string | null): Promise<void> {
  const ids = useDashboard.getState().projects.map((p) => p.id).filter((p) => p !== id);
  const index = before ? ids.indexOf(before) : ids.length;
  ids.splice(index < 0 ? ids.length : index, 0, id);
  const projects = await unwrap(api.POST('/api/projects/order', { body: { ids } }));
  useDashboard.setState({ projects });
}

function RenameInput({ project, done }: { project: Project; done: () => void }) {
  const [value, setValue] = useState(project.name);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.select(), []);
  const commit = async () => {
    const name = value.trim();
    done();
    if (name && name !== project.name) await renameProject(project.id, name).catch(console.error);
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') void commit();
    if (e.key === 'Escape') done();
  };
  return (
    <input
      ref={ref}
      className="ad-input ad-ptabs__rename"
      aria-label="project name"
      value={value}
      maxLength={80}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={onKey}
      onBlur={() => void commit()}
    />
  );
}

export function ProjectTabs() {
  const projects = useDashboard((s) => s.projects);
  const current = useDashboard((s) => s.projectId);
  const setProject = useDashboard((s) => s.setProject);
  const openView = useDashboard((s) => s.openView);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [dropBefore, setDropBefore] = useState<string | null>(null);
  return (
    <nav className="ad-ptabs" aria-label="projects">
      <div className="ad-ptabs__list" role="tablist">
        {projects.map((project) => {
          const active = project.id === current;
          return (
            <div
              key={project.id}
              className={`ad-ptabs__tab${active ? ' ad-ptabs__tab--active' : ''}${dropBefore === project.id ? ' ad-ptabs__tab--drop' : ''}`}
              draggable={renaming !== project.id}
              onDragStart={(e) => e.dataTransfer.setData(TAB_MIME, project.id)}
              onDragOver={(e) => {
                if (!e.dataTransfer.types.includes(TAB_MIME)) return;
                e.preventDefault();
                setDropBefore(project.id);
              }}
              onDragLeave={() => setDropBefore(null)}
              onDrop={(e) => {
                const id = e.dataTransfer.getData(TAB_MIME);
                setDropBefore(null);
                if (id && id !== project.id) void moveProject(id, project.id).catch(console.error);
              }}
            >
              {renaming === project.id ? (
                <RenameInput project={project} done={() => setRenaming(null)} />
              ) : (
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className="ad-ptabs__label"
                  title={active ? 'Click to rename' : `Open ${project.name}`}
                  onClick={() => (active ? setRenaming(project.id) : void setProject(project.id))}
                >
                  {project.name}
                </button>
              )}
              {active && (
                <button
                  type="button"
                  className="ad-ptabs__icon"
                  aria-label="project settings"
                  title="Project settings"
                  onClick={() => openView('project-settings', { project: project.id })}
                >
                  <Settings size={13} />
                </button>
              )}
            </div>
          );
        })}
        <div
          className="ad-ptabs__end"
          onDragOver={(e) => {
            if (e.dataTransfer.types.includes(TAB_MIME)) e.preventDefault();
          }}
          onDrop={(e) => {
            const id = e.dataTransfer.getData(TAB_MIME);
            if (id) void moveProject(id, null).catch(console.error);
          }}
        >
          <button
            type="button"
            className="ad-ptabs__icon ad-ptabs__new"
            aria-label="New project"
            title="New project"
            onClick={() => setCreating(true)}
          >
            <Plus size={14} /> New project
          </button>
        </div>
      </div>
      {creating && <NewProjectDialog onClose={() => setCreating(false)} />}
    </nav>
  );
}

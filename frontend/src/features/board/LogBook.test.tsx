import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LogBook } from "./LogBook";
import { useBoard, type TaskView } from "./store";

function task(id: string, title: string, state: TaskView["state"]): TaskView {
  return {
    id,
    title,
    state,
    description: "",
    origin: "user",
    created_by: "user",
    project: "p1",
    group: null,
    agents: [],
    difficulty: null,
    priority: null,
    priority_by: null,
    difficulty_by: null,
    title_by: "user",
    description_by: null,
    max_agents: null,
    autostart: true,
    lead: null,
    lead_pin: null,
    progress: null,
    milestones: [],
    order: 0,
    created_group: false,
    created_at: "2026-12-15T10:00:00Z",
    started_at: null,
    done_at: null,
    cleanup: null,
    members: [],
    attention: 0,
    warnings: [],
    group_name: null,
    created_by_name: null,
    metrics: { agents: 0, messages: 0, tokens: 0, calls: 0, tokens_new: 0 },
  } as TaskView;
}

const completed = {
  id: "e1",
  title: "Wrote the grid docs",
  description: "",
  origin: "user",
  created_by_name: null,
  project: "p1",
  project_name: "hase",
  group_name: null,
  members: [],
  difficulty: null,
  difficulty_by: null,
  priority: null,
  priority_by: null,
  progress: null,
  milestones: [],
  metrics: null,
  created_at: "2026-12-14T10:00:00Z",
  started_at: null,
  done_at: "2026-12-15T12:00:00Z",
  closed: 1,
};
let logCalls = 0;

beforeEach(() => {
  logCalls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (req: Request) => {
      if (new URL(req.url).pathname === "/api/board/log") logCalls += 1;
      return new Response(JSON.stringify({ entries: [completed], total: 1 }), {
        headers: { "content-type": "application/json" },
      });
    }),
  );
  useBoard.setState({
    tasks: {
      t1: task("t1", "Port the solver", "running"),
      t2: task("t2", "Fix the mesh edges", "todo"),
      t3: task("t3", "Benchmark the grid", "staffing"),
    },
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("Log book", () => {
  it("lists open tasks by state above the completed ones", async () => {
    render(<LogBook projects={[]} />);
    expect(await screen.findByText("Wrote the grid docs")).toBeTruthy();
    expect(screen.getByText("Port the solver")).toBeTruthy();
    expect(screen.getByText("Fix the mesh edges")).toBeTruthy();
    expect(screen.getByText("Not yet started (1)")).toBeTruthy();
    expect(screen.getByText("3 open · 1 completed, newest first")).toBeTruthy();
  });

  it("filters by state and by the search", async () => {
    render(<LogBook projects={[]} />);
    await screen.findByText("Wrote the grid docs");
    fireEvent.click(screen.getByRole("button", { name: "Running" }));
    expect(screen.queryByText("Port the solver")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Completed" }));
    await waitFor(() =>
      expect(screen.queryByText("Wrote the grid docs")).toBeNull(),
    );
    const before = logCalls;
    fireEvent.change(
      screen.getByLabelText("Search the log book (regular expression)"),
      {
        target: { value: "mesh" },
      },
    );
    await waitFor(() =>
      expect(screen.queryByText("Benchmark the grid")).toBeNull(),
    );
    expect(screen.getByText("Fix the mesh edges")).toBeTruthy();
    expect(logCalls).toBe(before); // completed hidden: the server is not asked
  });
});

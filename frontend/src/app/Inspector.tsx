/** Right-hand node inspector: header with state and node actions, then registered tabs. */
import { useEffect, useState } from 'react';
import { isAgent, type GraphNode } from '../api/types';
import { Badge, Button, EmptyState, ErrorText, Row, Spacer, StateBadge, Tabs } from '../ui';
import { actionsFor, inspectorTabs, nodeActions, useRegistry, type ActionContext } from './registry';
import { EditableName } from './EditableName';
import { useDashboard } from './store';
import { renameNode } from '../features/canvas/actions';
import { modelText } from '../features/models/catalogue';
import { VaultRecovery } from './vault';

export function NodeActions({ node }: { node: GraphNode }) {
  const all = useRegistry(nodeActions);
  const openView = useDashboard((s) => s.openView);
  const select = useDashboard((s) => s.select);
  const [error, setError] = useState<unknown>(null);
  const ctx: ActionContext = { openView, select };
  return (
    <>
      <Row className="ad-inspector__actions">
        {actionsFor(node, all).map((action) => (
          <Button
            key={action.id}
            size="sm"
            variant={action.danger ? 'danger' : 'default'}
            onClick={async () => {
              setError(null);
              try {
                await action.run(node, ctx);
              } catch (err) {
                setError(err);
              }
            }}
          >
            {action.label}
          </Button>
        ))}
      </Row>
      <ErrorText error={error} />
    </>
  );
}

export function Inspector() {
  const node = useDashboard((s) => (s.selectedId ? s.nodes[s.selectedId] : undefined));
  const allTabs = useRegistry(inspectorTabs);
  const [active, setActive] = useState<string | undefined>();
  const wanted = useDashboard((s) => s.inspectorTab);
  useEffect(() => {
    if (wanted) {
      setActive(wanted);
      useDashboard.setState({ inspectorTab: null });
    }
  }, [wanted]);
  if (!node) return <EmptyState>Select a node to inspect it.</EmptyState>;
  const tabs = allTabs.filter((t) => t.kinds.includes(node.kind) && (!t.when || t.when(node)));
  return (
    <div className="ad-inspector">
      <div className="ad-inspector__header">
        <Row>
          <strong className="ad-inspector__name">
            <EditableName key={node.id} singleClick name={node.name} onSave={(name) => renameNode(node.id, name)} />
          </strong>
          <Badge>{node.kind}</Badge>
          <Spacer />
          {isAgent(node) && <StateBadge state={node.state} />}
        </Row>
        {isAgent(node) && (
          <div className="ad-inspector__model" title="Agent CLI · model · effort">
            {modelText(node)}
          </div>
        )}
        {isAgent(node) && node.state === 'error' && node.error && (
          <div className="ad-inspector__error" role="alert">
            {node.error}
          </div>
        )}
        {isAgent(node) && <VaultRecovery agent={node} />}
        <NodeActions node={node} />
      </div>
      <Tabs
        active={tabs.some((t) => t.id === active) ? active : tabs[0]?.id}
        onChange={setActive}
        tabs={tabs.map(({ id, title, component: Tab }) => ({
          id,
          title,
          content: <Tab key={`${id}-${node.id}`} node={node} />,
        }))}
      />
    </div>
  );
}

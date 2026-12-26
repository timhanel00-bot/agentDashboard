import { Settings } from 'lucide-react';
import { registerView } from '../../app/registry';
import type { ViewParams } from '../../app/store';
import { Stack, Topic } from '../../ui';
import { BackupSection } from '../backup/BackupSection';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { AgentContainers, AgentPrograms } from '../programs/AgentPrograms';
import { ForgeAccounts } from '../repos/ForgeAccounts';
import { GeneralSettings } from '../settings/GeneralSettings';
import { ProviderSetup } from '../settings/ProviderSetup';

export function DashboardSettings({ params }: { params?: ViewParams }) {
  return (
    <Stack>
      <Topic title="Agents">
        <GeneralSettings />
        <ProviderSetup />
      </Topic>
      <Topic title="Bridges">
        <ScopeBridges scope="dashboard" kind="dashboard" />
      </Topic>
      <AgentPrograms />
      <AgentContainers />
      <ForgeAccounts key={params?.section} open={params?.section === 'forge-accounts'} />
      <BackupSection />
    </Stack>
  );
}

registerView({
  id: 'dashboard-settings',
  title: 'Dashboard settings',
  placement: 'drawer',
  zone: 'end',
  icon: Settings,
  order: 10,
  component: DashboardSettings,
});

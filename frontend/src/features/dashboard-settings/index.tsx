import { Settings } from 'lucide-react';
import { registerView } from '../../app/registry';
import { Stack, Topic } from '../../ui';
import { BackupSection } from '../backup/BackupSection';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { AgentContainers, AgentPrograms } from '../programs/AgentPrograms';
import { ForgeTokens } from '../repos/ForgeTokens';
import { GeneralSettings } from '../settings/GeneralSettings';
import { ProviderSetup } from '../settings/ProviderSetup';

export function DashboardSettings() {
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
      <ForgeTokens />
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

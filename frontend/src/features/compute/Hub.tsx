/** The gateway hub: this computer, where every cord to a machine starts. */
import { Router, Settings } from 'lucide-react';
import { motion } from 'motion/react';
import { GatewaySetupButton } from '../bridge/GatewaySetup';
import { UpdateAction } from './Banner';
import type { Gateway, Model } from './derive';
import type { Rect } from './layout';
import { useCompute } from './store';

export const SPRING = {
  type: 'spring',
  stiffness: 260,
  damping: 32,
  mass: 0.9,
} as const;

export function Hub({ rect, gateway, m }: { rect: Rect; gateway: Gateway; m: Model }) {
  const select = useCompute((s) => s.select);
  const machines = m.groups.filter((g) => g.machine?.configured).length;
  const containers = m.topology.units.filter((u) => u.configured).length;
  const open = m.topology.units.reduce((n, u) => n + u.open.filter((t) => t.active).length, 0);
  // Without a machine the gateway cannot be asked whether it knows environments.
  const old = gateway.available && machines > 0 && !gateway.environments;
  const state = gateway.available ? (old ? 'old' : 'ok') : 'off';

  return (
    <motion.section
      className={`cx-hub cx-hub--${state}`}
      aria-label="computeMCP gateway"
      initial={false}
      animate={{ x: rect.x, y: rect.y, width: rect.w, minHeight: rect.h }}
      transition={SPRING}
    >
      <div className="cx-hub__head">
        <span className="cx-hub__icon">
          <Router size={18} />
        </span>
        <div>
          <div className="cx-hub__title">Gateway</div>
          <div className="cx-hub__sub">this computer</div>
        </div>
        {gateway.config && (
          <button
            type="button"
            className="cx-icon-btn cx-hub__gear"
            aria-label="Gateway settings"
            title="Gateway settings and configuration files"
            onClick={() => select({ kind: 'gateway', id: 'gateway' })}
          >
            <Settings size={14} />
          </button>
        )}
      </div>
      <div className="cx-hub__status">
        <span className={`cx-led cx-led--${state === 'off' ? 'failed' : 'connected'}`} />
        {gateway.available ? 'running' : 'not running'}
        {gateway.version && <span className="cx-hub__version">computeMCP {gateway.version}</span>}
      </div>
      {gateway.available && (
        <div className="cx-hub__stats">
          <span>
            <b>{machines}</b> machine{machines === 1 ? '' : 's'}
          </span>
          <span>
            <b>{containers}</b> container{containers === 1 ? '' : 's'}
          </span>
          <span>
            <b>{open}</b> open
          </span>
        </div>
      )}
      {gateway.available && (
        <div className="cx-hub__caps">
          <span className="cx-hub__url">{gateway.gateway.replace(/^https?:\/\//, '')}</span>
          {gateway.environments && <span className="cx-chip cx-chip--ok">environments</span>}
          {old && (
            <span className="cx-chip cx-chip--warn" title="This gateway loads no environments. Update it to add them.">
              no environments
            </span>
          )}
        </div>
      )}
      {!gateway.available && (
        <div className="cx-hub__action">
          <div className="cx-hub__note">{gateway.detail || 'Set up computeMCP on this computer.'}</div>
          <GatewaySetupButton />
        </div>
      )}
      {(gateway.can_update || old) && gateway.available && (
        <div className="cx-hub__action">
          <UpdateAction gateway={gateway} compact />
        </div>
      )}
    </motion.section>
  );
}

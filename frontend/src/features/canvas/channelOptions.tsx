/**
 * Channel options (PLAN.md 11.9): a small panel under the label of a selected channel edge.
 * Direction (two-way or one-way, with flip), files (on/off and the size limit per message) and
 * paused. Changes go straight to `PATCH /api/channels/{id}`; the store follows the events.
 */
import { useEffect, useState } from 'react';
import { ArrowLeftRight } from 'lucide-react';
import { api, unwrap } from '../../api/client';
import type { Channel } from '../../api/types';
import type { components } from '../../api/schema';
import { Checkbox } from '../../ui';

export type ChannelOptions = Channel['options'];
type OptionsPatch = components['schemas']['ChannelOptionsPatch'];

export function patchChannel(id: string, body: { options?: OptionsPatch; flip?: boolean }) {
  return unwrap(
    api.PATCH('/api/channels/{channel_id}', {
      params: { path: { channel_id: id } },
      body,
    }),
  );
}

/** One-line summary for tooltips and tests: "one-way, files up to 20 MB, paused". */
export function describeOptions(options: ChannelOptions | undefined): string {
  if (!options) return 'two-way';
  const parts = [options.direction === 'one_way' ? 'one-way' : 'two-way'];
  parts.push(options.files ? `files up to ${options.max_file_mb} MB` : 'no files');
  if (options.paused) parts.push('paused');
  return parts.join(', ');
}

export function ChannelOptionsPanel({
  channel,
  from,
  to,
  used,
  onError,
}: {
  channel: Channel;
  /** Names of the ends of the selected edge, source first (for the direction text). */
  from: string;
  to: string;
  /** How many messages went over the edge, in words; null where they are not counted. */
  used?: string | null;
  onError: (message: string | null) => void;
}) {
  const options = channel.options;
  const [limit, setLimit] = useState(String(options.max_file_mb));
  useEffect(() => setLimit(String(options.max_file_mb)), [options.max_file_mb]);
  const oneWay = options.direction === 'one_way';

  const apply = (body: { options?: OptionsPatch; flip?: boolean }) => {
    onError(null);
    patchChannel(channel.id, body).catch((err: unknown) => onError(err instanceof Error ? err.message : String(err)));
  };
  const saveLimit = () => {
    const value = Math.round(Number(limit));
    if (!Number.isFinite(value) || value < 1 || value > 1000) {
      setLimit(String(options.max_file_mb));
      onError('The size limit is 1 to 1000 MB.');
      return;
    }
    if (value !== options.max_file_mb) apply({ options: { max_file_mb: value } });
  };

  return (
    <div
      className="ad-channel-options nodrag nopan nowheel"
      role="group"
      aria-label={`Options of channel ${channel.name}`}
      onClick={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
      // Keys stay in the panel (Delete must not delete the edge), except Escape, which closes it.
      onKeyDown={(e) => {
        if (e.key !== 'Escape') e.stopPropagation();
      }}
    >
      {used && (
        <div className="ad-channel-options__used" data-testid="edge-messages">
          {used}
        </div>
      )}
      <div className="ad-channel-options__row" role="radiogroup" aria-label="Direction">
        <button
          type="button"
          role="radio"
          aria-checked={!oneWay}
          className={`ad-channel-options__seg${oneWay ? '' : ' is-on'}`}
          onClick={() => {
            if (oneWay) apply({ options: { direction: 'both' } });
          }}
        >
          Two-way
        </button>
        <button
          type="button"
          role="radio"
          aria-checked={oneWay}
          className={`ad-channel-options__seg${oneWay ? ' is-on' : ''}`}
          onClick={() => {
            if (!oneWay) apply({ options: { direction: 'one_way' } });
          }}
        >
          One-way
        </button>
        <button
          type="button"
          className="ad-icon-btn"
          aria-label="Flip direction"
          title="Flip direction (swap the ends of every edge of this channel)"
          disabled={!oneWay}
          onClick={() => apply({ flip: true })}
        >
          <ArrowLeftRight size={13} />
        </button>
      </div>
      {oneWay && (
        <div className="ad-channel-options__hint" data-testid="channel-direction">
          {from} → {to}
        </div>
      )}
      <Checkbox label="Files allowed" checked={options.files} onChange={(files) => apply({ options: { files } })} />
      {options.files && (
        <label className="ad-channel-options__limit">
          up to
          <input
            className="ad-input"
            type="number"
            min={1}
            max={1000}
            value={limit}
            aria-label="File size limit per message (MB)"
            onChange={(e) => setLimit(e.target.value)}
            onBlur={saveLimit}
            onKeyDown={(e) => {
              if (e.key === 'Enter') saveLimit();
            }}
          />
          MB per message
        </label>
      )}
      <Checkbox label="Paused" checked={options.paused} onChange={(paused) => apply({ options: { paused } })} />
    </div>
  );
}

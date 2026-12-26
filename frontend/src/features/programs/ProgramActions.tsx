/** The answer to an `update` attention item: fetch the new release, or do not ask about it again. */
import { Button, ErrorText, Row } from '../../ui';
import { changeProgram, usePrograms, useProgramsLoaded } from './store';
import { useBusy } from './useBusy';

export function ProgramActions({ itemId }: { itemId: string }) {
  useProgramsLoaded();
  const program = usePrograms((s) => s.programs?.find((p) => p.attention === itemId));
  const { busy, error, run } = useBusy();
  const running = program?.state === 'running';
  const act = (action: 'update' | 'discard') => program && void run(() => changeProgram(program.provider, action));
  return (
    <>
      <Row>
        <Button size="sm" variant="primary" disabled={busy || running || !program} onClick={() => act('update')}>
          {running ? 'Updating…' : 'Update'}
        </Button>
        <Button size="sm" disabled={busy || running || !program} onClick={() => act('discard')}>
          Discard
        </Button>
      </Row>
      {running && <p role="status">{program.detail}</p>}
      {program?.state === 'failed' && <ErrorText error={program.detail} />}
      <ErrorText error={error} />
    </>
  );
}

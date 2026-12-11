/**
 * The gateway's TOML files, edited in place: a panel over the Map with the files on the left, the
 * text in the middle and, before saving, what changes. The server checks every text with the
 * gateway's own loader; nothing here knows computeMCP's keys.
 */
import { AlertTriangle, ArrowLeft, Check, FileCode2, Lock, X } from 'lucide-react';
import { motion } from 'motion/react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { Button, ErrorText, Spinner, confirmAction } from '../../ui';
import { useBridge } from '../bridge/store';
import { RestartNote } from './GatewaySheet';
import { checkFile, readFile, saveFile, useCompute, type GatewayFileResult, type GatewayFileText } from './store';
import { diff, tableLine, tokens, type DiffLine } from './toml';

/** Line height of the text, the colours behind it and the line numbers (compute.css). */
const LINE = 19;

interface Draft {
  base: GatewayFileText;
  text: string;
}

type Step =
  | { at: 'edit' }
  | { at: 'review'; result: GatewayFileResult }
  /** The file changed on disk: `now` is what stands there. */
  | { at: 'conflict'; now: GatewayFileText };

const isChanged = (e: unknown) => {
  if (!(e instanceof ApiError) || e.status !== 409) return false;
  try {
    return (JSON.parse(e.message) as { changed?: boolean }).changed === true;
  } catch {
    return false;
  }
};

export function FileEditor({ open }: { open: { file: string; table: string; lines?: string[] } }) {
  const revision = useBridge((s) => s.revision);
  const config = useCompute((s) => s.config);
  const loadConfig = useCompute((s) => s.loadConfig);
  const close = useCompute((s) => s.closeFile);
  const [name, setName] = useState(open.file);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [step, setStep] = useState<Step>({ at: 'edit' });
  const [result, setResult] = useState<GatewayFileResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [goto, setGoto] = useState<{ line: number } | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const draft = drafts[name];
  const dirty = (d: Draft | undefined) => !!d && d.text !== d.base.text;
  const unsaved = Object.keys(drafts).filter((n) => dirty(drafts[n]));

  useEffect(() => {
    loadConfig().catch(setError);
  }, [loadConfig]);
  useEffect(() => setName(open.file), [open]);
  // The text area had the focus and is gone now: the panel keeps listening to the keys.
  useEffect(() => {
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus();
  }, [step.at]);
  const known = draft !== undefined;
  useEffect(() => {
    if (known) return;
    let gone = false;
    readFile(name)
      .then((base) => {
        if (gone) return;
        setDrafts((d) => ({ ...d, [name]: d[name] ?? { base, text: base.text } }));
        const line = open.table && name === open.file ? tableLine(base.text, open.table) : null;
        if (line) setGoto({ line });
      })
      .catch((e: unknown) => !gone && setError(e));
    return () => {
      gone = true;
    };
  }, [name, known, open]);

  // The dashboard wrote the file (setup lines it found, a setting in a sheet): a text without
  // changes of the user follows it.
  const clean = useRef(false);
  clean.current = known && !dirty(draft) && step.at === 'edit' && !busy;
  useEffect(() => {
    if (!clean.current) return;
    readFile(name)
      .then(
        (base) => clean.current && setDrafts((d) => (d[name]?.base.hash === base.hash ? d : { ...d, [name]: { base, text: base.text } })),
      )
      .catch(() => undefined); // saving compares again
  }, [revision, name]);

  const show = (next: string) => {
    setName(next);
    setStep({ at: 'edit' });
    setResult(null);
    setError(null);
    setGoto(null);
  };
  const edit = (text: string) => {
    setDrafts((d) => ({ ...d, [name]: { ...d[name], text } }));
    setResult(null);
    setError(null);
  };

  const leave = useCallback(async () => {
    if (
      unsaved.length &&
      !(await confirmAction({
        title: 'Discard your changes?',
        body: `${unsaved.join(', ')} ${unsaved.length === 1 ? 'is' : 'are'} not saved.`,
        confirmLabel: 'Discard',
        danger: true,
      }))
    )
      return;
    close();
  }, [unsaved, close]);

  /** Ask the server; `then` gets the answer. A file changed meanwhile leads to the comparison. */
  async function ask(work: typeof checkFile, then: (r: GatewayFileResult) => void) {
    if (!draft || busy) return;
    setBusy(true);
    setError(null);
    try {
      then(await work({ name, text: draft.text, hash: draft.base.hash }));
    } catch (e) {
      if (!isChanged(e)) setError(e);
      else {
        try {
          setStep({ at: 'conflict', now: await readFile(name) });
        } catch (gone) {
          setError(gone);
        }
      }
    } finally {
      setBusy(false);
    }
  }
  const failed = (r: GatewayFileResult) => {
    setResult(r);
    setStep({ at: 'edit' });
    const line = r.problems.find((p) => p.line)?.line;
    if (line) setGoto({ line });
  };
  const check = () => ask(checkFile, (r) => (r.problems.length ? failed(r) : setResult(r)));
  const review = () => ask(checkFile, (r) => (r.problems.length ? failed(r) : setStep({ at: 'review', result: r })));
  const save = () =>
    ask(saveFile, (r) => {
      if (!r.saved || !r.file) return failed(r);
      const file = r.file;
      setDrafts((d) => ({ ...d, [name]: { base: file, text: file.text } }));
      setResult(r);
      setStep({ at: 'edit' });
    });

  const onKey = (e: React.KeyboardEvent) => {
    // The panel takes its own keys: none of them reaches the shortcuts of the page behind it.
    e.stopPropagation();
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (step.at === 'review') void save();
      else if (step.at === 'edit' && dirty(draft)) void review();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      if (step.at !== 'edit') setStep({ at: 'edit' });
      // Out of the text first (Tab indents there), then out of the editor.
      else if (document.activeElement instanceof HTMLTextAreaElement) panel.current?.focus();
      else void leave();
    }
  };

  const files = config?.files ?? [];
  return (
    <motion.div
      ref={panel}
      className="cx-file"
      role="dialog"
      aria-label="Configuration files"
      tabIndex={-1}
      initial={{ opacity: 0, y: 24 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: 24 }}
      transition={{ duration: 0.2, ease: [0.2, 0, 0, 1] }}
      onKeyDown={onKey}
    >
      <header className="cx-file__head">
        <FileCode2 size={16} />
        <span className="cx-file__title">{name}</span>
        {dirty(draft) && <span className="cx-chip cx-chip--warn">not saved</span>}
        <span className="cx-file__path">{files.find((f) => f.name === name)?.path}</span>
        <button type="button" className="cx-icon-btn" aria-label="Close the editor" onClick={() => void leave()}>
          <X size={16} />
        </button>
      </header>
      <nav className="cx-file__list" aria-label="Files">
        {files.map((f) => (
          <button
            key={f.name}
            type="button"
            className={`cx-file__entry${f.name === name ? ' cx-file__entry--on' : ''}`}
            aria-current={f.name === name || undefined}
            disabled={!!f.reason || busy}
            title={f.reason ? `${f.path}: ${f.reason}` : f.path}
            onClick={() => show(f.name)}
          >
            {f.reason ? <Lock size={12} /> : <FileCode2 size={12} />}
            <span>{f.name}</span>
            {dirty(drafts[f.name]) && <i className="cx-file__dot" title="not saved" />}
          </button>
        ))}
      </nav>
      <div className="cx-file__main">
        {!draft ? (
          error == null && <Spinner />
        ) : step.at === 'edit' ? (
          <>
            <Hidden file={draft.base} />
            {name === open.file && !!open.lines?.length && <FoundLines lines={open.lines} />}
            <TextEditor
              key={name}
              text={draft.text}
              marks={Object.fromEntries((result?.problems ?? []).filter((p) => p.line).map((p) => [p.line!, p.message]))}
              goto={goto}
              disabled={busy}
              onChange={edit}
            />
          </>
        ) : step.at === 'review' ? (
          <Review before={draft.base.text} after={draft.text} result={step.result} />
        ) : (
          <Conflict base={draft.base} now={step.now} />
        )}
      </div>
      <footer className="cx-file__foot">
        <Outcome
          result={step.at === 'edit' ? result : null}
          canRestart={config?.can_restart ?? false}
          onLine={(line) => setGoto({ line })}
        />
        <ErrorText error={error} />
        <div className="cx-file__actions">
          {step.at === 'edit' && (
            <>
              <Button
                size="sm"
                disabled={!draft || busy}
                onClick={() => void check()}
                title="Ask the gateway's computeMCP whether it loads; saves nothing"
              >
                Check
              </Button>
              <Button size="sm" variant="primary" disabled={!dirty(draft) || busy} onClick={() => void review()}>
                Review changes
              </Button>
              <kbd className="cx-file__key">Ctrl S</kbd>
              {dirty(draft) && (
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => edit(draft.base.text)}>
                  Back to the saved text
                </Button>
              )}
            </>
          )}
          {step.at === 'review' && (
            <>
              <Button size="sm" variant="primary" disabled={busy} onClick={() => void save()}>
                Save and reload
              </Button>
              <kbd className="cx-file__key">Ctrl S</kbd>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => setStep({ at: 'edit' })}>
                <ArrowLeft size={13} /> Back to the text
              </Button>
            </>
          )}
          {step.at === 'conflict' && (
            <>
              <Button
                size="sm"
                variant="primary"
                onClick={() => {
                  const base = step.now;
                  setDrafts((d) => ({ ...d, [name]: { ...d[name], base } }));
                  setStep({ at: 'edit' });
                }}
              >
                Keep my text
              </Button>
              <Button
                size="sm"
                onClick={() => {
                  const base = step.now;
                  setDrafts((d) => ({ ...d, [name]: { base, text: base.text } }));
                  setStep({ at: 'edit' });
                }}
              >
                Take the file&apos;s text
              </Button>
              <span className="cx-sheet__note">
                With your text, the next review shows the changes above as taken back, unless you enter them again.
              </span>
            </>
          )}
          {busy && <Spinner />}
        </div>
      </footer>
    </motion.div>
  );
}

/** Setup lines the dashboard found but did not write, to take over by hand. */
function FoundLines({ lines }: { lines: string[] }) {
  const line = `provision-env = [${lines.map((l) => JSON.stringify(l)).join(', ')}]`;
  const [copied, setCopied] = useState(false);
  return (
    <div className="cx-file__note cx-file__found">
      <span>Found on the host, for the [bundle] table:</span>
      <code>{line}</code>
      <Button
        size="sm"
        onClick={() =>
          void navigator.clipboard?.writeText(line).then(
            () => setCopied(true),
            () => undefined,
          )
        }
      >
        {copied ? 'Copied' : 'Copy'}
      </Button>
    </div>
  );
}

/** What is not in the text, so nobody looks for it or thinks it is gone. */
function Hidden({ file }: { file: GatewayFileText }) {
  if (!file.clients && !file.hidden) return null;
  return (
    <div className="cx-file__note">
      <Lock size={12} />
      <span>
        {file.clients > 0 && (
          <>
            {file.clients} client{file.clients === 1 ? '' : 's'} of the dashboard&apos;s tasks {file.clients === 1 ? 'is' : 'are'} left out
            here and kept in the file.{' '}
          </>
        )}
        {file.hidden > 0 && (
          <>
            Tokens show as <code>&lt;hidden …&gt;</code>: leave the mark, and the value stays.
          </>
        )}
      </span>
    </div>
  );
}

/** A text area with line numbers over the same text in colours. */
function TextEditor({
  text,
  marks,
  goto,
  disabled,
  onChange,
}: {
  text: string;
  marks: Record<number, string>;
  goto: { line: number } | null;
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const area = useRef<HTMLTextAreaElement>(null);
  const colours = useRef<HTMLPreElement>(null);
  const numbers = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => tokens(text), [text]);
  const sync = () => {
    const at = area.current;
    if (!at) return;
    if (colours.current) colours.current.style.transform = `translate(${-at.scrollLeft}px, ${-at.scrollTop}px)`;
    if (numbers.current) numbers.current.style.transform = `translateY(${-at.scrollTop}px)`;
  };
  useLayoutEffect(sync, [text]);
  useEffect(() => {
    const at = area.current;
    if (!goto || !at) return;
    const before = at.value
      .split('\n')
      .slice(0, goto.line - 1)
      .join('\n').length;
    const start = goto.line > 1 ? before + 1 : 0;
    at.focus({ preventScroll: true });
    at.setSelectionRange(start, start);
    at.scrollTop = Math.max(0, (goto.line - 4) * LINE);
    at.scrollLeft = 0;
    sync();
  }, [goto]);
  return (
    <div className="cx-code">
      <div className="cx-code__numbers" aria-hidden>
        <div ref={numbers}>
          {lines.map((_, i) => (
            <div key={i} className={marks[i + 1] ? 'cx-code__number--bad' : undefined} title={marks[i + 1]}>
              {i + 1}
            </div>
          ))}
        </div>
      </div>
      <div className="cx-code__text">
        <pre ref={colours} aria-hidden>
          {lines.map((line, i) => (
            <div
              key={i}
              className={`cx-code__line${marks[i + 1] ? ' cx-code__line--bad' : goto?.line === i + 1 ? ' cx-code__line--at' : ''}`}
            >
              {line.map((t, k) => (
                <span key={k} className={`cx-toml--${t.tone}`}>
                  {t.text}
                </span>
              ))}
              {'\n'}
            </div>
          ))}
        </pre>
        <textarea
          ref={area}
          aria-label="Text of the file"
          value={text}
          readOnly={disabled}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          wrap="off"
          onScroll={sync}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Tab' || e.shiftKey || e.ctrlKey || e.altKey) return;
            e.preventDefault();
            // Through the browser's own editing, so that undo knows it.
            document.execCommand('insertText', false, '    ');
          }}
        />
      </div>
    </div>
  );
}

/** What the last check or save said. */
function Outcome({
  result,
  canRestart,
  onLine,
}: {
  result: GatewayFileResult | null;
  canRestart: boolean;
  onLine: (line: number) => void;
}) {
  if (!result) return null;
  if (result.problems.length)
    return (
      <div className="cx-file__problems" role="alert">
        {result.problems.map((p) => (
          <div key={p.message} className="cx-file__problem">
            <AlertTriangle size={14} />
            {p.line && (
              <button type="button" className="cx-link" onClick={() => onLine(p.line!)}>
                Line {p.line}
              </button>
            )}
            <span>{p.message}</span>
          </div>
        ))}
        <div className="cx-sheet__note">{result.note || 'Nothing was saved.'}</div>
      </div>
    );
  return (
    <div role="status">
      <div className="cx-file__good">
        <Check size={14} />
        {result.saved
          ? result.note || 'Saved, and the gateway loaded it.'
          : 'The gateway’s computeMCP loads this text. Nothing is saved yet.'}
      </div>
      {result.saved && result.reconnect.length > 0 && <Reconnect units={result.reconnect} />}
      {result.saved && result.restart.length > 0 && <RestartNote keys={result.restart} canRestart={canRestart} />}
    </div>
  );
}

const Reconnect = ({ units }: { units: string[] }) => (
  <div className="cx-sheet__note">
    {units.join(', ')} {units.length === 1 ? 'is' : 'are'} connected and use{units.length === 1 ? 's' : ''} the new settings after a stop
    and a new connect.
  </div>
);

/** Before saving: the changed lines, what would run, and when it counts. */
function Review({ before, after, result }: { before: string; after: string; result: GatewayFileResult }) {
  return (
    <div className="cx-review">
      {result.commands.length > 0 && (
        <div className="cx-review__commands" role="alert">
          <strong>
            <AlertTriangle size={14} /> This text runs commands on your machines.
          </strong>
          <ul>
            {result.commands.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      )}
      <DiffView before={before} after={after} />
      {result.restart.length > 0 && (
        <div className="cx-sheet__note">
          Needs a restart of the gateway, which you can start after saving:{' '}
          {result.restart.map((k) => (
            <code key={k}>{k} </code>
          ))}
        </div>
      )}
      {result.reconnect.length > 0 && <Reconnect units={result.reconnect} />}
    </div>
  );
}

function Conflict({ base, now }: { base: GatewayFileText; now: GatewayFileText }) {
  return (
    <div className="cx-review">
      <div className="cx-review__commands" role="alert">
        <strong>
          <AlertTriangle size={14} /> {base.name} was changed since you opened it.
        </strong>
        Nothing was saved. This is what changed in the file meanwhile:
      </div>
      <DiffView before={base.text} after={now.text} />
    </div>
  );
}

const SIGN: Record<DiffLine['kind'], string> = { same: ' ', add: '+', del: '−' };

function DiffView({ before, after }: { before: string; after: string }) {
  const groups = useMemo(() => diff(before, after), [before, after]);
  if (!groups.length) return <div className="cx-sheet__note">No line differs.</div>;
  return (
    <div className="cx-diff" role="table" aria-label="Changed lines">
      {groups.map((group, g) => (
        <div key={g} className="cx-diff__group" role="rowgroup">
          {group.map((line, i) => (
            <div key={i} className={`cx-diff__line cx-diff__line--${line.kind}`} role="row">
              <span role="cell">{line.old ?? ''}</span>
              <span role="cell">{line.now ?? ''}</span>
              <span role="cell">{SIGN[line.kind]}</span>
              <code role="cell">{line.text}</code>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

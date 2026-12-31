import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { parseAsString, useQueryState, useQueryStates } from 'nuqs';
import {
  FileArrowUp,
  Moon,
  Sun,
  X,
} from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { SessionExplorer } from '@/explorer/SessionExplorer';
import { SessionExplorerSkeleton } from '@/explorer/SessionExplorerStates';
import type { WindowKey } from '@/core/windowOptions';
import { SessionMapSourceProvider } from '@/data/SourceContext';
import { demoSource, dirRelativeUrl } from '@/data/demoSource';
import { fileSource, type OpenResult } from '@/data/fileSource';
import { httpSource, probeServer } from '@/data/httpSource';
import type { SessionMapSource } from '@/data/source';
import { useSessionExplorerStatus } from '@/data/hooks';
import { AccountChip, useAccount, WelcomeGate } from '@/app/AccountGate';
import { isLocalBase } from '@/data/account';
import { PlatformBanner } from '@/app/PlatformBanner';
import { useTheme } from '@/app/theme';
import { useFileDrop } from '@/app/useFileDrop';
import {
  APP_QUERY_PARSERS,
  SAMPLE_QUERY,
  SampleModeProvider,
  showsOpenedFiles,
  type SampleMode,
} from '@/app/sampleMode';

type Mode = 'probing' | 'server' | 'demo';

/** `?server=http://host:port` points the viewer at a server on this machine
 * (e.g. `vite dev` against a running CLI); default is same-origin. A non-local
 * host is ignored: the parameter is attacker-controllable (a link), and pointing
 * this UI at an arbitrary origin would render its content as if it were your
 * own sessions. */
export function serverBaseForParam(p: string | null): string {
  return p && isLocalBase(p) ? p : '';
}

/** A non-empty `?server=` value present in the URL but rejected by the loopback policy. */
export function ignoredServerParam(p: string | null): string | null {
  return p != null && p !== '' && !isLocalBase(p) ? p : null;
}

/** Local server if `/api/status` answers, else the bundled demo sessions.
 *
 * `?demo` still forces the demo, but it is read as a query param rather than
 * latched at mount, so "See sample" can switch into the demo and Back can
 * switch out of it -- both are just the URL changing. The probe runs either
 * way, because the answer is what tells us whether there are real sessions to
 * go back to. */
function useProbedMode(base: string): Mode {
  const [mode, setMode] = useState<Mode>('probing');
  useEffect(() => {
    let live = true;
    const ac = new AbortController();
    void probeServer(base, { signal: ac.signal }).then((ok) => {
      if (live) setMode(ok ? 'server' : 'demo');
    });
    return () => {
      live = false;
      ac.abort();
    };
  }, [base]);
  return mode;
}

export function App() {
  // Reactive to URL changes (nuqs tracks pushState/replaceState and Back/Forward).
  const [serverParam] = useQueryState('server', parseAsString);
  const base = useMemo(() => serverBaseForParam(serverParam), [serverParam]);
  const ignoredServer = ignoredServerParam(serverParam);
  const [dismissedServer, setDismissedServer] = useState<string | null>(null);
  const probed = useProbedMode(base);
  const server = useMemo(() => httpSource(base), [base]);
  // Only the CLI's own server knows about the signup; demo and files never ask.
  const account = useAccount(base, probed === 'server');
  const demo = useMemo(() => demoSource(), []);
  const files = useMemo(() => fileSource(), []);
  // Opened files take over the view; "Back" returns to the base source.
  const [showFiles, setShowFiles] = useState(false);
  // bumped when files are added: `files.id` changes, this re-renders onto it
  const [filesVersion, setFilesVersion] = useState(0);
  const [notice, setNotice] = useState<OpenResult | null>(null);
  const [srcParam, setSrcParam] = useQueryState('src', parseAsString);
  const [fileNoticeDismissed, setFileNoticeDismissed] = useState(false);
  // `demo` doubles as the sample switch: present means show the bundled
  // sessions, absent means the user's own. `sample` is the reveal state of
  // the locked block, kept in the URL so it survives the source swap.
  // `sq` (the sessions search) and `win` (the time window) are here because
  // they decide which sessions the explorer can select at all.
  const [sampleQuery, setSampleQuery] = useQueryStates(APP_QUERY_PARSERS);
  const sampleActive = sampleQuery.demo !== null;
  const mode: Mode = sampleActive ? 'demo' : probed;
  const windowKey = sampleQuery.win ?? 'all';
  const setWindowKey = (key: WindowKey | null) => setSampleQuery({ win: key });
  const inputRef = useRef<HTMLInputElement>(null);

  const openFiles = useCallback(
    async (list: File[]) => {
      const result = await files.addFiles(list);
      setNotice(result.failed.length || !result.added.length ? result : null);
      if (result.added.length) {
        setFileNoticeDismissed(false);
        setFilesVersion((v) => v + 1);
        setShowFiles(true);
        // Opening a file leaves the sample: it is the user replacing the
        // view, and the sample now bypasses the file source rather than
        // closing it, so leaving it in place would hide what they opened.
        void setSampleQuery({
          demo: null,
          sample: null,
          session: result.added[0],
          view: null,
        });
      }
    },
    [files, setSampleQuery]
  );
  const dragging = useFileDrop((f) => void openFiles(f));

  const sampleMode = useMemo<SampleMode>(
    () => ({
      active: sampleActive,
      canExit: probed === 'server',
      // Pushed, not replaced: swapping the view out from under someone is
      // only acceptable if the browser's own Back button undoes it. What the
      // query clears, and why, is `SAMPLE_QUERY`. `showFiles` is deliberately
      // left alone -- the sample bypasses an opened file (see `source` below)
      // instead of closing it, so Back returns to the file-backed session.
      show: () => void setSampleQuery(SAMPLE_QUERY, { history: 'push' }),
      exit: () =>
        void setSampleQuery({
          demo: null,
          sample: null,
          session: null,
          view: null,
        }),
    }),
    [sampleActive, probed, setSampleQuery]
  );

  const baseSource = mode === 'server' ? server : demo;
  const openedFiles = showsOpenedFiles({
    showFiles,
    fileCount: files.size,
    sampleActive,
  });
  useEffect(() => {
    if (openedFiles && srcParam !== 'files') void setSrcParam('files');
  }, [openedFiles, srcParam, setSrcParam]);
  useEffect(() => {
    if (srcParam !== 'files') setFileNoticeDismissed(false);
  }, [srcParam]);
  const showFileReloadNotice =
    srcParam === 'files' &&
    files.size === 0 &&
    !openedFiles &&
    !sampleActive &&
    !fileNoticeDismissed;
  const source: SessionMapSource = useMemo(
    () => (openedFiles ? files : baseSource),
    [openedFiles, files, baseSource, filesVersion]
  );
  const picker = (
    <>
      <input
        ref={inputRef}
        type="file"
        accept=".json,.gz,application/json,application/gzip"
        multiple
        hidden
        onChange={(e) => {
          const list = Array.from(e.target.files ?? []);
          e.target.value = '';
          if (list.length) void openFiles(list);
        }}
      />
      <Button variant="outline" size="sm" className="gap-1.5" onClick={() => inputRef.current?.click()}>
        <FileArrowUp size={14} aria-hidden />
        Open map file
      </Button>
    </>
  );

  return (
    <div className="flex h-screen min-h-[700px] w-full flex-col gap-3 px-6 py-3">
      <SessionMapSourceProvider source={source}>
        <SampleModeProvider value={sampleMode}>
        <AppBar
          mode={mode}
          source={source}
          picker={picker}
          onBack={
            openedFiles
              ? () => {
                  setShowFiles(false);
                  void setSrcParam(null);
                }
              : undefined
          }
          baseLabel={baseSource.label}
          account={mode === 'server' ? <AccountChip base={base} state={account.data} /> : null}
        />
        {ignoredServer && dismissedServer !== ignoredServer ? (
          <div
            role="note"
            aria-label="Server parameter warning"
            className="flex shrink-0 items-center justify-between gap-3 rounded-lg border border-ds-brand-subtlest bg-ds-brand-lightest px-3 py-2 ds-text-body-xs-medium text-ds-text-default"
          >
            <span>
              Ignored non-local <code className="font-mono">?server=</code> URL; only localhost, 127.0.0.1 and [::1]
              are allowed. Showing this origin or demo sessions instead.
            </span>
            <button
              type="button"
              aria-label="Dismiss server parameter warning"
              onClick={() => setDismissedServer(ignoredServer)}
              className="shrink-0"
            >
              <X size={14} aria-hidden />
            </button>
          </div>
        ) : null}
        {mode !== 'probing' ? <PlatformBanner /> : null}
        {mode === 'demo' && source === demo ? (
          <Banner>
            Demo sessions. Run <code className="font-mono">uvx agentplay</code> (or{' '}
            <code className="font-mono">pipx run agentplay</code>) to see your own, or drop a map
            file anywhere on this page.
          </Banner>
        ) : null}
        {showFileReloadNotice ? (
          <div
            role="note"
            aria-label="Reloaded file session notice"
            className="flex shrink-0 items-center justify-between gap-3 rounded-lg border border-ds-brand-subtlest bg-ds-brand-lightest px-3 py-2 ds-text-body-xs-medium text-ds-text-default"
          >
            <span>
              Opened files live only in this browser tab, so refreshing lost the map file
              behind this link. Re-select its <code className="font-mono">.json</code> or{' '}
              <code className="font-mono">.json.gz</code> file to reopen this session;
              the viewer will not swap in an unrelated session.
            </span>
            <div className="flex shrink-0 items-center gap-3">
              <Button variant="outline" size="sm" onClick={() => inputRef.current?.click()}>
                Choose map file
              </Button>
              <button
                type="button"
                aria-label="Dismiss file reload notice"
                onClick={() => {
                  setFileNoticeDismissed(true);
                  void setSrcParam(null);
                }}
                className="shrink-0"
              >
                <X size={14} aria-hidden />
              </button>
            </div>
          </div>
        ) : null}
        {notice ? <OpenNotice result={notice} onClose={() => setNotice(null)} /> : null}
        {mode === 'probing' ? (
          <SessionExplorerSkeleton />
        ) : (
          <SessionExplorer
            key={`explorer:${source.id}`}
            windowKey={windowKey}
            onWindowChange={(k) => void setWindowKey(k === 'all' ? null : k)}
            emptyAction={picker}
          />
        )}
        {mode === 'server' && source === server ? <WelcomeGate base={base} state={account.data} /> : null}
        </SampleModeProvider>
      </SessionMapSourceProvider>
      {dragging ? <DropOverlay /> : null}
    </div>
  );
}

function AppBar({
  mode,
  source,
  picker,
  onBack,
  baseLabel,
  account,
}: {
  mode: Mode;
  source: SessionMapSource;
  picker: ReactNode;
  onBack?: () => void;
  baseLabel: string;
  account: ReactNode;
}) {
  const { theme, toggle } = useTheme();
  const status = useSessionExplorerStatus();
  const count = mode === 'probing' ? null : (status.data?.mapCount ?? null);
  return (
    <header className="flex shrink-0 items-center gap-3">
      <div className="flex items-center gap-2">
        <img src={dirRelativeUrl("entelligence-logo.svg", document.baseURI)} alt="" className="size-7" />
        <span className="ds-text-body-sm-semibold text-ds-text-darker">agentplay</span>
      </div>
      {mode !== 'probing' ? (
        <Badge variant="keyline">
          {source.label}
          {count != null ? ` · ${count} ${count === 1 ? 'map' : 'maps'}` : ''}
        </Badge>
      ) : null}
      {onBack ? (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-ds-text-subtle" onClick={onBack}>
          Back to {baseLabel.toLowerCase()}
        </Button>
      ) : null}
      <div className="ml-auto flex items-center gap-2">
        {account}
        {picker}
        <Button
          variant="ghost"
          size="iconSm"
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          onClick={toggle}
        >
          {theme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
        </Button>
      </div>
    </header>
  );
}

function Banner({ children }: { children: ReactNode }) {
  return (
    <div
      role="note"
      className="shrink-0 rounded-lg border border-ds-brand-subtlest bg-ds-brand-lightest px-3 py-2 ds-text-body-xs-medium text-ds-text-default"
    >
      {children}
    </div>
  );
}

function OpenNotice({ result, onClose }: { result: OpenResult; onClose: () => void }) {
  const failed = result.failed;
  return (
    <div
      role="alert"
      className="flex shrink-0 items-start gap-2 rounded-lg border border-ds-danger-subtler bg-ds-danger-subtlest px-3 py-2 ds-text-body-xs-medium text-ds-danger-darkest"
    >
      <div className="flex-1">
        {failed.length
          ? `${failed.length === 1 ? 'One file' : `${failed.length} files`} could not be opened: ${failed
              .map((f) => `${f.name} (${f.reason})`)
              .join(', ')}.`
          : 'No session maps found in those files.'}
      </div>
      <button type="button" aria-label="Dismiss" onClick={onClose} className="shrink-0">
        <X size={14} aria-hidden />
      </button>
    </div>
  );
}

function DropOverlay() {
  return (
    <div
      aria-hidden
      className="pointer-events-none fixed inset-3 z-50 flex items-center justify-center rounded-2xl border-2 border-dashed border-ds-brand-subtler bg-ds-surface-white/80 backdrop-blur-sm"
    >
      <div className="flex flex-col items-center gap-2">
        <FileArrowUp size={28} className="text-ds-brand-subtle" aria-hidden />
        <p className="ds-text-body-sm-semibold text-ds-text-darker">Drop session maps to open them</p>
        <p className="ds-text-body-xs-medium text-ds-text-subtle">
          .json or .json.gz, read in this tab only
        </p>
      </div>
    </div>
  );
}

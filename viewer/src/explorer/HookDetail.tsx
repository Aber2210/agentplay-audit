import { Skeleton } from '@/components/ui/skeleton';
import { useHookDetail } from '@/data/hooks';
import { SessionExplorerError } from '@/data/errors';

/** Recovery copy for unavailable hook details. The server intentionally
 * unifies non-local / unconfigured / unknown refs into `not_found` (anti-
 * enumeration); `gone` (410, transcript deleted) and transport/server
 * failures each get their own recovery action. */
export function hookDetailFallbackText(error: unknown, isError: boolean): string {
  const code = error instanceof SessionExplorerError ? error.code : '';
  if (isError && code === 'gone') {
    return 'The session transcript was deleted from this machine, so hook details are no longer on disk. Restore the transcript file (or re-run the session) to read them again.';
  }
  if (isError && code !== 'not_found') {
    return 'Could not load hook details from the local agentplay server. Check that agentplay view is still running, then reopen this event.';
  }
  return 'Details stay on the machine that recorded the session. Open this session on that machine; if the transcript is in a custom folder on this machine, add it to AGENTPLAY_CLAUDE_HOMES and restart.';
}

/** What a failed hook said and ran. A map never carries this text, so it is
 * read from the transcript on demand and only on the recording machine. */
export function HookDetail({
  sessionId,
  uuid,
}: {
  sessionId: string;
  uuid: string;
}) {
  const query = useHookDetail(sessionId, uuid);
  if (query.isPending && query.fetchStatus !== 'idle')
    return (
      <div className="mt-2 flex flex-col gap-1" aria-hidden>
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-2/3" />
      </div>
    );
  const { message, command } = query.data ?? {};
  if (!message && !command)
    return (
      <p className="mt-2 ds-text-body-xs-medium text-ds-text-subtler">
        {hookDetailFallbackText(query.error, query.isError)}
      </p>
    );
  return (
    <div className="mt-2 flex flex-col gap-1.5 ds-text-body-xs-medium">
      {message ? (
        <div>
          <div className="text-ds-text-subtle">message</div>
          <p className="max-h-24 overflow-y-auto whitespace-pre-wrap break-words text-ds-text-darker">
            {message}
          </p>
        </div>
      ) : null}
      {command ? (
        <div>
          <div className="text-ds-text-subtle">command</div>
          <code className="block break-all font-mono text-ds-text-darker">
            {command}
          </code>
        </div>
      ) : null}
    </div>
  );
}

import { z } from 'zod';

/**
 * Session Explorer API boundary.
 *
 * The three data endpoints (`status`, `sessions`, `map`) answer in camelCase,
 * and the map document itself is `agentplay/v1` (the older
 * `entelligence.session-map/v1` name is the same document shape and is
 * accepted too), fetched from whatever URL the data source's `map` batch hands back.
 *
 * The map schema is lenient on additive growth but strict on core identity
 * and structural fields: unknown keys pass through (`passthrough`) and many
 * additive fields default (with JSON Schema `null` normalized to the same
 * defaults), while `schema` (v1 and its legacy literal), `session.id`,
 * `session.startedAt`, `events` (required array) and `events[].kind` /
 * `targets[].touch` stay required and strictly typed so malformed maps fail
 * cleanly at the boundary instead of rendering broken state.
 */

export const SESSION_MAP_SCHEMA_V1 = 'agentplay/v1';
/** The same v1 document under its original name; readers accept both. */
export const SESSION_MAP_SCHEMA_V1_LEGACY = 'entelligence.session-map/v1';

export const sessionExplorerStatusSchema = z
  .object({
    success: z.boolean().optional(),
    available: z.boolean().catch(false).default(false),
    mapCount: z.number().catch(0).default(0),
    latestSessionDate: z.string().nullable().catch(null).default(null),
    // Additive progress info from `agentplay view`'s background scanner; absent otherwise.
    build: z
      .object({
        running: z.boolean().catch(false),
        found: z.number().catch(0),
        built: z.number().catch(0),
        failed: z.number().catch(0),
        error: z.string().nullable().optional(),
      })
      .passthrough()
      .nullable()
      .optional(),
  })
  .passthrough();
export type SessionExplorerStatus = z.infer<typeof sessionExplorerStatusSchema>;

/** Session-list `repos`: a server sends either plain names or
 * `{name, remote}` objects reduced from the commit summary. Normalize both
 * to the display name `SessionList` renders. */
const sessionRepoNameSchema = z
  .union([
    z.string(),
    z
      .object({ name: z.string().optional(), remote: z.string().optional() })
      .passthrough(),
  ])
  .transform((repo) =>
    (typeof repo === 'string' ? repo : (repo.name ?? repo.remote ?? '')).trim()
  )
  .catch('');

export const sessionExplorerSessionSchema = z
  .object({
    sessionId: z.string(),
    sessionDate: z.string().nullable().default(null),
    startedAt: z.string(),
    endedAt: z.string().nullable().default(null),
    durationMs: z.number().default(0),
    agentTool: z.string().default('claude-code'),
    models: z.array(z.string()).default([]),
    repos: z
      .array(sessionRepoNameSchema)
      .default([])
      .transform((repos) => repos.filter((r) => r.length > 0)),
    calls: z.number().default(0),
    requests: z.number().default(0),
    subagents: z.number().default(0),
    errors: z.number().default(0),
    filesTouched: z.number().default(0),
    costUsd: z.number().default(0),
    tokens: z.number().default(0),
    userTurns: z.number().default(0),
    sessionTitle: z.string().nullable().default(null),
    contentHash: z.string().nullable().default(null),
    bytesGz: z.number().nullable().default(null),
    updatedAt: z.string().nullable().default(null),
    // optional signal summary (render when present)
    errorsBySource: z
      .record(z.string(), z.number())
      .optional()
      .catch(undefined),
    retries: z.number().optional().catch(undefined),
    delays: z.number().optional().catch(undefined),
    maxContext: z.number().optional().catch(undefined),
    compactions: z.number().optional().catch(undefined),
    // All optional: an older server omits them.
    role: z.string().nullable().optional().catch(undefined),
    parentSessionId: z.string().nullable().optional().catch(undefined),
    tasks: z.number().optional().catch(undefined),
    outputs: z.record(z.string(), z.number()).optional().catch(undefined),
    prs: z
      .array(
        z
          .object({
            repo: z.string().optional(),
            number: z.number().optional(),
            url: z.string().optional(),
            state: z.string().optional(),
          })
          .passthrough()
      )
      .optional()
      .catch(undefined),
  })
  .passthrough();
export type SessionExplorerSession = z.infer<
  typeof sessionExplorerSessionSchema
>;

export const sessionExplorerSessionsSchema = z
  .object({
    success: z.boolean().optional(),
    sessions: z.array(sessionExplorerSessionSchema).default([]),
    nextCursor: z.string().nullable().default(null),
    hasMore: z.boolean().default(false),
  })
  .passthrough();
export type SessionExplorerSessionsPage = z.infer<
  typeof sessionExplorerSessionsSchema
>;

/** One map entry in the batch answer: where to fetch it and its hash. */
export const sessionExplorerMapMetaSchema = z
  .object({
    sessionId: z.string(),
    url: z.string().min(1),
    schemaVersion: z.number().default(1),
    contentHash: z.string().min(1),
    bytesGz: z.number().nullable().default(null),
  })
  .passthrough();
export type SessionExplorerMapMeta = z.infer<
  typeof sessionExplorerMapMetaSchema
>;

/** An id the server has no map for (unknown or removed row). */
export const sessionExplorerMapMissingSchema = z
  .object({ sessionId: z.string(), status: z.literal('not_found') })
  .passthrough();

/** `map/?session_id=A&session_id=B…` (1-20 ids). */
export const sessionExplorerMapBatchSchema = z
  .object({
    success: z.boolean().optional(),
    expiresIn: z.number().default(300),
    maps: z
      .array(
        z.union([sessionExplorerMapMetaSchema, sessionExplorerMapMissingSchema])
      )
      .default([]),
  })
  .passthrough();
export type SessionExplorerMapBatch = z.infer<
  typeof sessionExplorerMapBatchSchema
>;
export type SessionExplorerMapItem = SessionExplorerMapBatch['maps'][number];

/** `GET /api/prompt-images`: the images pasted into each user turn. `turn` is
 * 1-based over the session's main-agent user events (see `promptImageTurns`). */
export const promptImagesResponseSchema = z
  .object({
    success: z.boolean().optional(),
    turns: z
      .array(
        z
          .object({
            turn: z.number().int(),
            images: z
              .array(
                z
                  .object({
                    i: z.number().int(),
                    pasteId: z.number().nullable().catch(null).default(null),
                    mediaType: z.string().catch('').default(''),
                    available: z.boolean().catch(false).default(false),
                  })
                  .passthrough()
              )
              .default([]),
          })
          .passthrough()
      )
      .default([]),
  })
  .passthrough();
export type PromptImagesResponse = z.infer<typeof promptImagesResponseSchema>;

/** `GET /api/hook-detail`: what one failed hook said and ran. Free text that
 * a map never carries; the server reads it from the transcript on demand. */
export const hookDetailResponseSchema = z
  .object({
    success: z.boolean().optional(),
    message: z.string().nullable().catch(null).default(null),
    command: z.string().nullable().catch(null).default(null),
  })
  .passthrough();
export type HookDetailResponse = z.infer<typeof hookDetailResponseSchema>;

export const isMapFound = (
  item: SessionExplorerMapItem
): item is SessionExplorerMapMeta =>
  'url' in item && typeof item.url === 'string';

// --- map document ---------------------------------------------------------

const touchSchema = z.enum(['hit', 'read', 'edit']);

/** `targets[].op` / `files[].op`: closed vocabulary; JSON `null` normalizes to absent. */
const fileOpSchema = z.preprocess(
  (v) => (v == null ? undefined : v),
  // Unknown `op` is dropped neutrally to `undefined` (never rewritten to a real op).
  z
    .enum(['create', 'modify', 'delete', 'rename-from', 'rename-to'])
    .optional()
    .catch(undefined)
);

// The CLI writes JSON, where an absent value is `null`, not a missing key.
// JSON Schema declares many fields `type: [..., "null"]`: accept explicit null
// and normalize to the same output the field already produced for `undefined`
// (zod `.default()` alone only fires on `undefined`). Keep `optStr`/`optNum`/
// `optInt` nullish so existing `x ?? default` readers behave identically.
const optNum = z.number().finite().nullish();
const optInt = z.number().int().finite().nullish();
const optStr = z.string().nullish();
const nonNegInt = z.number().int().finite().nonnegative();
const numDefault = (d: number) =>
  z.preprocess((v) => (v == null ? undefined : v), z.number().finite().default(d));
const strDefault = (d: string) =>
  z.preprocess((v) => (v == null ? undefined : v), z.string().default(d));
const boolDefault = (d: boolean) =>
  z.preprocess((v) => (v == null ? undefined : v), z.boolean().default(d));
const optBool = z.preprocess(
  (v) => (v == null ? undefined : v),
  z.boolean().optional()
);
const optNonNegIntUndef = z.preprocess(
  (v) => (v == null ? undefined : v),
  nonNegInt.optional()
);
const optStrUndef = z.preprocess(
  (v) => (v == null ? undefined : v),
  z.string().optional()
);

/** `events[].vcs`: a VCS/PR-hosting operation. `action` is an open
 * vocabulary (git subcommands, `<noun>_<verb>` for gh/glab) except the three
 * closed PR-creation states (`pr_create`, `pr_create_attempt`,
 * `pr_create_failed`), so it stays `z.string()` rather than an enum. */
const vcsSchema = z
  .object({
    provider: z.string(),
    action: z.string(),
    repo: optStr,
    number: optNum,
  })
  .passthrough()
  .optional();

const targetSchema = z
  .object({
    file: optNonNegIntUndef,
    scope: z.literal('outside').optional(),
    label: optStrUndef,
    touch: touchSchema,
    op: fileOpSchema,
  })
  .passthrough();

export const sessionMapEventSchema = z
  .object({
    seq: nonNegInt.nullish(),
    t: z.number().finite().nonnegative().default(0),
    kind: z.string(),
    agent: strDefault('main'),
    err: boolDefault(false),
    tool: optStr,
    verb: optStr,
    targets: z.array(targetSchema).optional(),
    // PR creation, tool categories (`cat` open for forward-added categories)
    vcs: vcsSchema,
    cat: optStr,
    outBytes: optNum,
    dur: optNum,
    server: optStr,
    skill: optStr,
    subagentType: optStr,
    model: optStr,
    child: optStr,
    host: optStr,
    in: optNum,
    cw: optNum,
    cr: optNum,
    out: optNum,
    cost: optNum,
    chars: optNum,
    // signals: tool/MCP/subagent failures and retries
    errClass: optStr,
    exitCode: optNum,
    retryOf: optInt,
    attempt: optInt,
    // llm response metadata (never text)
    latency: optNum,
    stop: optStr,
    thinking: optBool,
    toolCalls: optNum,
    textChars: optNum,
    // error events
    source: optStr,
    hook: optStr,
    hookEvent: optStr,
    srcUuid: optStr,
    retry: optBool,
    // delay events
    cause: optStr,
    ms: optNum,
    ref: optInt,
    // compaction events
    trigger: optStr,
    preTokens: optNum,
    postTokens: optNum,
    // Additive in v1: task number + driving model on
    // every event, prompt shape on user turns (counts only, never content),
    // and the fields of the output kinds.
    task: optInt,
    images: optNum,
    urls: optNum,
    repo: optStr,
    sha: optStr,
    files: optNum,
    ins: optNum,
    del: optNum,
    number: optNum,
    url: optStr,
    tracker: optStr,
    action: optStr,
    id: optStr,
    title: optStr,
    bytes: optNum,
    version: optNum,
    name: optStr,
    from: optStr,
    to: optStr,
  })
  .passthrough();

/** `tasks[]`: the CLI's own segmentation (`source: "segments"`) or
 * one task per user-turn window (`"turns"`). `startSeq`/`endSeq` are
 * inclusive event sequence numbers. */
export const sessionMapTaskSchema = z
  .object({
    n: z.number().int().finite(),
    id: optStr,
    name: optStr,
    source: optStr,
    startSeq: optInt,
    endSeq: optInt,
    startT: optNum,
    endT: optNum,
    firstTurn: optInt,
    lastTurn: optInt,
  })
  .passthrough();

export const sessionMapSchema = z
  .object({
    schema: z.union([
      z.literal(SESSION_MAP_SCHEMA_V1),
      z.literal(SESSION_MAP_SCHEMA_V1_LEGACY),
    ]),
    session: z
      .object({
        id: z.string(),
        agentTool: strDefault('claude-code'),
        cliVersion: optStr,
        startedAt: z.string(),
        durationMs: numDefault(0),
        models: z.array(z.string()).default([]),
        // Open string (like outcome): unknown pathMode labels degrade instead of failing.
        pathMode: optStr,
        truncated: boolDefault(false),
        skippedLines: nonNegInt.nullable().optional(),
        // one of pr_created | verified | blocked | interrupted |
        // unresolved_errors | completed | incomplete; open string so an
        // unrecognized value degrades to its own label instead of failing.
        outcome: optStr,
        role: optStr,
        parentSessionId: optStr,
      })
      .passthrough(),
    totals: z
      .object({
        calls: numDefault(0),
        requests: numDefault(0),
        userTurns: numDefault(0),
        subagents: numDefault(0),
        errors: numDefault(0),
        tokens: numDefault(0),
        costUsd: numDefault(0),
        filesTouched: numDefault(0),
        errorsBySource: z.record(z.string(), z.number()).default({}),
        errorsByClass: z.record(z.string(), z.number()).default({}),
        retries: optNum,
        delays: optNum,
        delayMs: optNum,
        maxContext: optNum,
        compactions: optNum,
        llmLatencyP50: optNum,
        llmLatencyP95: optNum,
        outputTokens: optNum,
        prsCreated: optNum,
        filesCreated: optNum,
        filesDeleted: optNum,
        tasks: optNum,
        commits: optNum,
        prsMerged: optNum,
        prsClosed: optNum,
        prComments: optNum,
        ticketsCreated: optNum,
        ticketsUpdated: optNum,
        artifacts: optNum,
        skillsCreated: optNum,
        skillsUpdated: optNum,
        modelSwitches: optNum,
        promptChars: optNum,
        promptImages: optNum,
        promptUrls: optNum,
      })
      .passthrough(),
    repos: z
      .array(
        z
          .object({ id: z.string(), name: z.string(), remote: optStr })
          .passthrough()
      )
      .default([]),
    files: z
      .array(
        z
          .object({
            id: z.number().int().finite(),
            repo: z.string(),
            path: z.string(),
            reads: numDefault(0),
            edits: numDefault(0),
            hits: numDefault(0),
            first: optNum,
            // last op seen for this file across the whole doc; a lens must
            // not read this for its own scope (see fileCoverage/recomputeTotals)
            op: fileOpSchema,
          })
          .passthrough()
      )
      .default([]),
    // Confirmed PR/MRs; `seq` points at the creating event's seq.
    prs: z
      .array(
        z
          .object({
            provider: z.string(),
            repo: optStr,
            number: z.number().finite(),
            url: z.string(),
            seq: z.number().int().finite(),
            state: optStr,
          })
          .passthrough()
      )
      .default([]),
    agents: z
      .array(
        z
          .object({
            id: z.string(),
            parent: z.string().nullable().default(null),
            // Open string: unrecognized agent kinds degrade to their own label instead of failing.
            kind: strDefault('main'),
            subagentType: optStr,
            launchSeq: optInt,
            start: numDefault(0),
            end: numDefault(0),
            calls: numDefault(0),
            requests: numDefault(0),
            tokens: numDefault(0),
            cost: numDefault(0),
            outcome: optStr,
          })
          .passthrough()
      )
      .default([]),
    // Required by JSON Schema (`required: [..., "events"]`); never defaulted.
    events: z.array(sessionMapEventSchema),
    // A malformed tasks block must never fail the whole map: drop it and
    // fall back to per-user-turn windows.
    tasks: z.array(sessionMapTaskSchema).optional().catch(undefined),
  })
  .passthrough();

export type SessionMap = z.infer<typeof sessionMapSchema>;
export type SessionMapEvent = SessionMap['events'][number];
export type SessionMapFile = SessionMap['files'][number];
export type SessionMapAgent = SessionMap['agents'][number];
export type SessionMapPr = SessionMap['prs'][number];
export type FileOp = NonNullable<SessionMapFile['op']>;

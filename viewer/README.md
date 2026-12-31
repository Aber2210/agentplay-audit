# agentplay viewer

The Session Explorer as a standalone single-page app: a radial map of the
files, MCP servers and tools, skills, subagents, web hosts, error classes,
models and outputs a coding-agent session touched (other tool calls appear
on the timeline and event details), a replayable timeline, and the details panels beside them. It reads
`agentplay/v1` map documents (the older `entelligence.session-map/v1` name
is the same shape and is accepted too).

![Session Explorer, light](../docs/images/explorer-light.png)
![Session Explorer, dark](../docs/images/explorer-dark.png)

Vite + React 19 + TypeScript + Tailwind 3. Data through TanStack Query, URL
state (selected session, scope, tabs, timeline chips and axis) through nuqs,
so those view settings are shareable links (playback position after a deep
link and in-memory dropped files are not fully persisted in URLs yet).

## Develop

```bash
pnpm install
pnpm dev             # http://localhost:5173, demo sessions
AGENTPLAY_SERVER=http://127.0.0.1:7317 pnpm dev   # proxy /api to `agentplay view --no-open`
                    # (start that with AGENTPLAY_DEV_ORIGINS=http://localhost:5173 so the signup card can post)
pnpm test            # vitest: model, data-layer and component tests
pnpm run test:coverage  # same, with the CI coverage thresholds (92/80/90/93)
pnpm run test:node-helpers  # node --test suites for E2E helpers and bundle sync script
pnpm typecheck
pnpm e2e             # real Chromium smoke: server + static hosting + cross-origin (preflight rejects a bundle out of sync with dist/; needs python/.venv)
pnpm build           # tsc -b && vite build -> dist/ (with THIRD_PARTY_LICENSES.txt)
pnpm run build:bundled  # cross-platform build + sync dist/ into python/src/agentplay/viewer (Node script, works on Windows)
pnpm run e2e:full       # single clean-checkout command: build:bundled + e2e
node scripts/make-demo.mjs      # regenerate public/demo (deterministic)
node scripts/screenshots.mjs    # after a build: ../docs/images/explorer-{light,dark}.png
```

`dist/` uses relative asset paths (`base: './'`), so it can be served from a
directory URL ending in `/` (trailing-slash directory contract; runtime `demo/`
and logo URLs normalize `document.baseURI` to end in `/`). The Python package
ships `dist/` copied to `python/src/agentplay/viewer/` and serves it next to its API.

## Data sources

Every component reads through one injected `SessionMapSource`
(`src/data/source.ts`):

```ts
interface SessionMapSource {
  id: string; label: string;
  status(): Promise<Status>;
  sessions(p: { from?, to?, search?, pageSize?, cursor? }): Promise<SessionsPage>;
  maps(ids: string[]): Promise<MapBatch>;
  fetchMap(meta: MapMeta): Promise<SessionMap>;
}
```

`App.tsx` picks one at load:

| Source | When | What it reads |
| --- | --- | --- |
| `httpSource(base)` | `GET /api/status` answers JSON | the local CLI server (contract below) |
| `demoSource()` | no server, or `?demo` in the URL | `demo/index.json` + `demo/<file>` static files |
| `fileSource()` | you drop or pick files | `.json` / `.json.gz` maps, parsed in the tab, never uploaded |

Drag-and-drop works anywhere on the page in every mode; opened files replace
the list until you click "Back". `?server=http://127.0.0.1:PORT` (or `localhost` /
`[::1]`) points the viewer at another **loopback** origin on this machine — a
non-loopback host is ignored with a visible warning banner. `?server=` tracks
URL navigation (Back/Forward updates the server). Cross-origin `?server=` works
on statically hosted viewer pages (no restrictive CSP); pages served directly by
`agentplay view` carry `Content-Security-Policy: connect-src 'self'`, which blocks
cross-port API fetches by browser policy.

### Local server contract

All answers are camelCase JSON, validated by the zod schemas in
`src/core/schema.ts`:

- `GET /api/status` -> `{success, available, mapCount, latestSessionDate}`
- `GET /api/sessions?from=&to=&search=&pageSize=50&cursor=` ->
  `{success, sessions: [row], nextCursor, hasMore}`
- `GET /api/map?session_id=A&session_id=B` -> `{success, expiresIn, maps:
  [{sessionId, url, schemaVersion, contentHash, bytesGz} | {sessionId, status:
  "not_found"}]}` (up to 20 `session_id` values per request; extras are currently
  silently ignored, `bytesGz` is currently `null` and `url` points to `/api/map-doc`)
- `GET <url>` (`/api/map-doc?id=...`) -> plain JSON map document
  (`Content-Type: application/json; charset=utf-8`), with `ETag` (matching
  `If-None-Match` returns 304 with an empty body), `Cache-Control: no-store` and
  `Cross-Origin-Resource-Policy: same-origin`. The local server merges task
  labels from its local index into this response for local loopback viewers
  only; the stored map and `agentplay export` never contain them.

Two additional local-only endpoints serve Claude Code transcript extras on
demand (never from imported maps, and only for transcripts under configured
Claude homes for a loopback client passing the Host/Origin/Fetch-Site gates):
`/api/prompt-images` and `/api/prompt-image`, and `/api/hook-detail`.
`/api/account` (`GET` state, `POST` signup/disconnect with JSON content type
and allowed Origin) manages the optional email signup.

## Embedding

The explorer is a plain component tree. To embed it in another React app:

```tsx
<QueryClientProvider client={queryClient}>
  <NuqsAdapter>                        {/* any nuqs adapter */}
    <SessionMapSourceProvider source={httpSource('https://maps.example')}>
      <div className="flex h-screen flex-col">
        <SessionExplorer windowKey="all" onWindowChange={setWindowKey} />
      </div>
    </SessionMapSourceProvider>
  </NuqsAdapter>
</QueryClientProvider>
```

Implement `SessionMapSource` for any other backend. The explorer fills the
height of its flex parent. It needs the `ds-*` tokens in
`src/styles/index.css` and the Tailwind theme in `tailwind.config.ts`; the
tokens are trimmed to what the explorer uses, light and dark (`.dark` on
`<html>`, set from `prefers-color-scheme` or `?theme=light|dark`).

## Layout

- `src/core/` pure TypeScript: map model, layout, scoping, signals, playback,
  timeline drawing, colours and palette tokens, schema and map-loading policy,
  with their tests (no React, nuqs, DOM storage or upper-layer imports).
- `src/explorer/` the React components and hooks, and `urlParams.ts` for the
  nuqs scope query parameters.
- `src/data/` the source interface, the three sources, and the TanStack
  Query hooks the components call.
- `src/components/`, `src/lib/`, `src/hooks/` the small UI kit (shadcn-style
  on Base UI), `cn`, browser storage stores (`lib/storageStores.ts`) and helpers.
- `public/demo/` synthetic demo sessions from `scripts/make-demo.mjs`
  (invented `acme/*` repos; every title starts with "Demo:").

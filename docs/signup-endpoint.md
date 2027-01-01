# The signup endpoint

The viewer's optional welcome card asks for an email. **Email signup is disabled
by default (opt-in)** so a public beta install never contacts an external signup
service out of the box. When — and only when — signup is explicitly enabled, the
local server can send an event with one `POST` (see
[`python/src/agentplay/account.py`](../python/src/agentplay/account.py)).

## Default off and opt-in rules

- **Default (no signup environment variables set)**: `GET /api/account` returns
  `enabled: false`, the viewer keeps the welcome card hidden (`showsWelcome`
  requires `enabled === true`), and the local server answers `POST /api/account`
  `action: "signup"` with **403 `code: "signup_disabled"`** without making any
  external HTTP request. Direct `account.send` / `sign_up` calls also refuse to
  send when not opted in.
- **Explicit opt-in** (either one enables the feature flag; the URL still has to
  pass `allowed_url`, and `network_disabled()` still vetoes):
  - `AGENTPLAY_SIGNUP_OPT_IN=1` (also accepts `true`, `yes`, `on`, case-insensitive)
    enables the built-in `DEFAULT_SIGNUP_URL`; or
  - setting `AGENTPLAY_SIGNUP_URL` to a non-empty URL both opts in and points the
    client at that endpoint (useful for self-hosting or testing).
- **Always-off override**: `DO_NOT_TRACK` or `AGENTPLAY_NO_NETWORK` (any non-false
  value) disables the card and blocks all sending even if the opt-in flags above
  are set.

The built-in `DEFAULT_SIGNUP_URL` constant remains in `account.py` for explicit
opt-in only. **Before shipping a release with signup enabled by default**, the
external server and privacy gates in the last section must be deployed and
verified online — those live outside this repository and cannot be completed by
local code commits.

## What is sent (when enabled)

```json
{"event": "signup", "email": "you@company.com", "installId": "3f9c…", "version": "0.1.0", "at": "2026-10-05T23:10:00Z"}
```

`event` is `signup` or `disconnect`. `installId` is a random id created on first
use and kept in `~/.agentplay/account.json`, so a disconnect can be matched to
its signup. Nothing about any session is ever sent.

## Reference Apps Script implementation (not deployed by this repo)

The script below is a **reference implementation** for a maintainer-operated
Google Sheet. Unlike a bare append-only logger it:

- checks email syntax and stops formula-injection cells;
- serializes updates with `LockService` so concurrent signups/disconnects cannot
  interleave rows;
- handles `disconnect` **immediately in code**: deletes that email's rows from
  `signups` and adds the address to a persistent `suppression` sheet (and blocks
  later `signup` rows for suppressed addresses), rather than leaving deletion to
  manual spreadsheet cleanup;
- supports optional server-side **Cloudflare Turnstile** token verification when
  `TURNSTILE_SECRET` is set in Apps Script **Project Settings → Script Properties**
  (the secret stays in Script Properties, never in the public client). If you
  enable `TURNSTILE_SECRET`, your client UI must also send a verified `turnstileToken`
  field in the JSON body — stock `agentplay` does **not** currently render a
  Turnstile widget or send `turnstileToken`, so leave that Script Property unset
  for stock clients and put a proxy/edge rate limiter in front for real launches.

> **Apps Script platform limits**: an anonymous Apps Script `doPost(e)` does not
> receive client IP addresses or arbitrary HTTP headers (`e.headers` is not
> available). Therefore IP-based rate limiting and WAF/CAPTCHA challenges must
> live in a proxy/edge layer in front of Apps Script (e.g. a Cloudflare Worker with
> Turnstile + rate-limit rules forwarding to `/exec`) or in a Cloud Function run
> with platform rate limits — not inside `doPost(e)` alone. Any secret embedded
> in an open-source client is public and is not an anti-abuse control.

1. Create a Google Sheet, then open **Extensions → Apps Script** from inside
   it, so the script is attached to that Sheet. A script made from
   script.google.com is attached to a different file.
2. Replace the editor's contents with this reference script. It creates
   `signups` (with a `status` column — mailers must only send to `confirmed`
   addresses, see double opt-in below) and `suppression` tabs on demand:

   ```js
   function doPost(e) {
     const lock = LockService.getScriptLock();
     if (!lock.tryLock(10000)) return reply({ ok: false, reason: 'busy' });
     try {
       const d = JSON.parse(e.postData && e.postData.contents || '{}');
       const event = d.event === 'disconnect' ? 'disconnect' : 'signup';
       const email = String(d.email || '').trim().slice(0, 254);
       if (!/^[^@\s\ufeff]{1,64}@[^@\s\ufeff]+\.[^@\s\ufeff]{2,}$/.test(email)) {
         return reply({ ok: false, reason: 'email' });
       }

       // Optional bot/abuse check (enabled only when TURNSTILE_SECRET Script Property is set).
       const secret = PropertiesService.getScriptProperties().getProperty('TURNSTILE_SECRET');
       if (secret) {
         const resp = UrlFetchApp.fetch('https://challenges.cloudflare.com/turnstile/v0/siteverify', {
           method: 'post',
           muteHttpExceptions: true,
           payload: { secret: secret, response: String(d.turnstileToken || '').slice(0, 2048) },
         });
         const verdict = JSON.parse(resp.getContentText() || '{}');
         if (!verdict.success) return reply({ ok: false, reason: 'challenge' });
       }

       const ss = SpreadsheetApp.getActive();
       const sup = ss.getSheetByName('suppression') ||
         ss.insertSheet('suppression').appendRow(['added', 'email', 'installId']);
       const signups = ss.getSheetByName('signups') ||
         ss.insertSheet('signups').appendRow(['received', 'event', 'email', 'installId', 'version', 'status', 'at']);

       if (event === 'disconnect') {
         deleteEmailRows_(signups, email);
         appendSuppressionIfNew_(sup, email, d.installId);
         return reply({ ok: true });
       }

       if (isSuppressed_(sup, email)) {
         return reply({ ok: false, reason: 'suppressed' });
       }
       const cell = (v, n) => String(v || '').slice(0, n).replace(/^[=+\-@\t\r]/, "'$&");
       // status = 'pending_double_optin' until your confirmation flow marks it 'confirmed'.
       signups.appendRow([new Date(), 'signup', cell(email, 254), cell(d.installId, 64),
         cell(d.version, 32), 'pending_double_optin', cell(d.at, 32)]);
       return reply({ ok: true });
     } finally {
       lock.releaseLock();
     }
   }

   function normEmail_(v) { return String(v || '').trim().toLowerCase(); }

   function deleteEmailRows_(sheet, email) {
     const target = normEmail_(email);
     const last = sheet.getLastRow();
     if (last < 2) return;
     const values = sheet.getRange(2, 3, last - 1, 1).getValues();
     for (let i = values.length - 1; i >= 0; i--) {
       if (normEmail_(values[i][0]) === target) sheet.deleteRow(i + 2);
     }
   }

   function isSuppressed_(sup, email) {
     const target = normEmail_(email);
     const last = sup.getLastRow();
     if (last < 2) return false;
     return sup.getRange(2, 2, last - 1, 1).getValues()
       .some(r => normEmail_(r[0]) === target);
   }

   function appendSuppressionIfNew_(sup, email, installId) {
     if (isSuppressed_(sup, email)) return;
     sup.appendRow([new Date(), email, String(installId || '').slice(0, 64)]);
   }

   function reply(body) {
     return ContentService.createTextOutput(JSON.stringify(body))
       .setMimeType(ContentService.MimeType.JSON);
   }
   ```

3. **Deploy → New deployment → Web app.** Execute as: *Me*. Who has access:
   *Anyone*. Copy the web app URL (it ends in `/exec`).
4. Try it locally (setting `AGENTPLAY_SIGNUP_URL` is also explicit opt-in):

   ```bash
   AGENTPLAY_SIGNUP_URL='https://script.google.com/macros/s/…/exec' agentplay view
   ```

5. To point an opt-in release at your endpoint, set `DEFAULT_SIGNUP_URL` in
   `account.py` and enable via `AGENTPLAY_SIGNUP_OPT_IN=1` (or default opt-in only
   after all external gates below pass). To change the script later without
   changing its URL: **Deploy → Manage deployments → edit → Version: New version**.
   A *new deployment* gets a new URL.

The URL must be `https` to a trusted host (`script.google.com`, its
`script.googleusercontent.com` redirect, or `entelligence.ai`), or `http` to this
machine for testing. Redirects are checked the same way. To send to another
host, add it to `TRUSTED_HOSTS` in `account.py`; any other URL turns the card off.

The endpoint must answer `{"ok": true}` once the row/state is written. Anything
else, including Apps Script's HTML error page (which it serves with status 200
when the script throws), counts as a failed signup: the viewer shows the retry
message and nothing is stored locally.

## External compliance gates required before enabling signup by default

None of these can be completed by editing local files alone; each requires
maintainer deployment and online verification:

- **Double opt-in confirmation flow & mailer filtering**: `pending_double_optin`
  rows must only receive a confirmation link; only after the user confirms does
  your backend set `status = 'confirmed'` (and remove `suppression` only on an
  explicit authenticated re-confirmation). Marketing sends must filter to
  `confirmed` recipients only and skip any address present in `suppression`.
- **Marketing email compliance (CAN-SPAM / GDPR)**: every marketing message must
  include a working one-click unsubscribe / `List-Unsubscribe` header and sender
  postal address, and unsubscribe events must hit this endpoint's `disconnect`
  handler or an equivalent automatic suppression sync within the legal SLA.
- **Rate limiting / anti-spam at the edge**: deploy a proxy (e.g. Cloudflare Worker
  with Turnstile and per-IP rate limits, or an authenticated Cloud Function) in
  front of the Sheet endpoint; do not rely on open-source client secrets.
- **Privacy policy & UI link**: publish a reachable privacy policy URL and verify
  the opt-in card's privacy link points to that live URL (currently the viewer
  uses a single centralized URL constant in `entelligence.ts` pointing at the
  existing Entelligence site root — confirm its privacy page destination online).
- **Sending domain authentication**: SPF, DKIM and DMARC records for the actual
  sending domain, and verification that the unsubscribe endpoint is HTTPS and
  reachable without login.
- **Live parity**: verify whether the deployed Apps Script behind
  `DEFAULT_SIGNUP_URL` matches this reference (or update `docs/signup-endpoint.md`
  to match the real deployed version) before turning signup on by default.

## Testing without a sheet

```bash
python3 scripts/fake_signup_endpoint.py          # prints every event it receives
AGENTPLAY_SIGNUP_URL=http://127.0.0.1:8787/exec agentplay view
```

Setting `AGENTPLAY_SIGNUP_URL` counts as opt-in, so the card is shown against the
local fake endpoint.

## Turning it off (always)

`DO_NOT_TRACK=1` or `AGENTPLAY_NO_NETWORK=1` hides the card and blocks the
request, whatever endpoint or opt-in variable is set. Unsetting
`AGENTPLAY_SIGNUP_OPT_IN` and `AGENTPLAY_SIGNUP_URL` also returns the client to
the default off state.

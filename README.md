# Open Prospect

Open Prospect is a local research spreadsheet. Import companies, collect facts with
sources, then try different qualification rules before changing live results.
The sample below runs offline after installation. It costs $0 and needs no API keys.

## Start with Docker Compose

Install Git and Docker with Compose v2. Start Docker and run these commands.

```sh
git clone https://github.com/ambrose-hq/OpenClay.git
cd OpenClay
docker compose up
```

Wait for the API health check, then open [Open Prospect](http://localhost:3000).
The first build downloads dependencies. If ports 3000 or 8000 are busy,
change only the host port in the corresponding Compose mapping.
The API migrates PostgreSQL and generates a Fernet key in the persistent
`keys` volume on first start. Back up that volume separately from `pgdata`.
Use `docker compose down` to stop and keep both volumes.
By default the API uses one local workspace without authentication. Keep this
configuration on a trusted local machine.

## Try the sample

1. Choose **Start a list**, then **Upload a CSV**, and select
   [companies.csv](samples/companies.csv).
   Each company has a synthetic Count for testing. These values do not describe
   actual employee numbers. Keep the default field names and choose Domain as the
   domain key. Click **Import rows**. You should see 50 rows.
2. Choose **Add column**, name it `employees`, select **Research** and
   **Imported field**, and choose `count`. Ask “How many employees?” and save.
3. Add another column named `fit`. Choose **Formula** and enter `employees >= 200`.
4. Keep both budgets at zero. Choose **Start run**, then **Start now**. When it
   completes, click any result for its value, source, quote, cost and past results.
5. In **Simulate**, select `fit`. Enter `at least 500 employees` and choose
   **Suggest formula**, or enter `employees >= 500` directly. Check the formula,
   name the scenario Large, and choose **Preview**.
   Expect 40 qualified before and 25 after, with 25 kept, 15 dropped and zero new.
6. Review the dropped companies. Make another preview and select both scenarios to
   compare them. Choose **Apply to all rows**, then open **Export** and choose
   **Download CSV**. To undo, reopen the applied scenario before making other changes.

A preview uses direct research columns. A model judgement can replay stored facts
within the preview budget. Missing or stale facts require explicit Refresh.
The estimate uses previous provider prices and can be unknown. Applying to a
segment saves its rule for future runs until you undo it, replace it, or apply
a rule to all rows.
To permanently remove a table and its history, use
`DELETE /tables/{table_id}?confirm=ExactName` in the [API docs](http://localhost:8000/docs).
Only an owner can, and never through MCP. Stop runs first. Provider keys and recipe
definitions remain. Saved copies of search results, pages and AI replies are shared
by the workspace's tables, so they are erased when they expire, within about 24 hours.

## Python clients

From the repository root with Python 3.12 and the API running, install
`python -m pip install -r requirements.txt` in a virtual environment.
Set `OPENCLAY_URL` if the API is outside the default localhost port 8000.
Use `python -m clients --help` for all operations. For example, in a POSIX shell

```sh
python -m clients --json import-csv --file samples/companies.csv --mapping '{"Domain":"domain","Count":"count"}' --row-key-field domain
python -m clients --json add-column --table-id 1 --kind research --definition '{"name":"employees","prompt":"Employee count","source":"input","input_field":"count"}'
python -m clients --json run --table-id 1 --budget 0 --cell-budget 0 --wait
python -m clients export --table-id 1 --output results.csv
```

Use the returned table ID in place of 1. For stdio MCP, install
`python -m pip install -r clients/requirements.txt` and configure your
client to launch the virtual environment's Python with arguments
`-m clients.server` from this directory. Only connect trusted clients.
Both interfaces support create, import, add column, run, status, simulate,
compare, apply and export. The server accepts CSV text and returns CSV text.

### Remote MCP over HTTP

`python -m clients.server --http` serves the same tools over streamable HTTP
at `/mcp` (port `OPENCLAY_MCP_PORT`, default 8001) for agents on other machines.
Each caller sends `Authorization: Bearer <access key>`. The server checks it with
the API's `GET /v1/me` and forwards it on every call, so a caller only reaches its
own workspace. The server stores no tokens.

| Variable | Purpose |
|---|---|
| `OPENCLAY_MCP_URL` | Public URL of the endpoint, for example `https://mcp.example.com/mcp` (required) |
| `OPENCLAY_AUTH_ISSUER` | Authorization server URL advertised to clients (defaults to the MCP URL) |
| `OPENCLAY_MCP_BIND` | Address to listen on (default `127.0.0.1`) |
| `OPENCLAY_MCP_HOSTS` | Allowed `Host` headers, comma separated (default `localhost:*,127.0.0.1:*`) |
| `OPENCLAY_MCP_ORIGINS` | Allowed browser origins, comma separated (default none) |

With `OPENCLAY_AUTH=off` there is no token check, and the server refuses any
address that is not loopback. The CLI and stdio server send `OPENCLAY_TOKEN`
as the bearer token when it is set.

## Workspace access

Migration 0008 puts existing data in the Default workspace. Back up the database
before upgrading. Downgrading removes accounts and keys and is blocked if a
second workspace exists.

Set `OPENCLAY_AUTH=on` on the API to require bearer credentials for data routes.
In Compose, run `OPENCLAY_AUTH=on docker compose up --build`. The health check
remains public. The current web UI expects local mode.

From a trusted terminal, run
`docker compose exec api python -m shared.auth owner@example.com` with your
own address. This creates the first owner of the Default workspace or issues
a fresh session to an existing owner. The command prints a 12-hour bearer
token once. Keep it private.

Send `Authorization: Bearer <token>` with each request. The server derives the
workspace and role from the credential and its current membership.

| Request | Result |
|---|---|
| `GET /v1/me` | User, workspace ID, role and scopes for a valid session or access key |
| `POST /v1/access-keys` with `{"name":"integration"}` | New access key, including its token this one time |
| `GET /v1/access-keys` | Names, IDs and masked keys for the current workspace |
| `DELETE /v1/access-keys/{id}` | Revoke a key immediately |

Managing keys requires an owner session. Access keys can read and write
workspace data until revoked or their membership is removed. Use an access
key for the CLI or MCP. With `OPENCLAY_AUTH=off`, local data routes use the
Default workspace and `/v1/me` rejects token verification.

### Browser sign-in

Set `OPENCLAY_AUTH=on` and `OPENCLAY_ORIGIN` to the public HTTPS web origin
(for example `https://app.example.org`). Serve the API under `/api` on that
origin. Cookie-authenticated writes require a matching Origin header.
Session cookies are Secure, HttpOnly, SameSite=Lax and expire after 12 hours.
The following paths omit the proxy's `/api` prefix.

- Configure `OPENCLAY_GOOGLE_CLIENT_ID` and `OPENCLAY_GOOGLE_CLIENT_SECRET`.
  Register `https://app.example.org/api/v1/auth/google/callback` with Google
  using your own host. Navigate to `GET /v1/auth/google` to begin. Accounts
  outside Gmail and Google Workspace should use the email flow. The sign-in page
  offers Google only when both are set, which it reads from `GET /v1/auth/options`.
- Configure `OPENCLAY_SMTP_HOST`, `OPENCLAY_SMTP_PORT` (implicit TLS, default 465),
  `OPENCLAY_SMTP_FROM`, `OPENCLAY_SMTP_USER` and `OPENCLAY_SMTP_PASSWORD`.
  Send `{"email":"person@example.org"}` to `POST /v1/auth/magic-link` for a
  15-minute link, or to `POST /v1/invites` as an owner for a 48-hour member
  invitation. Requests within a minute of the previous send are coalesced.
  The sign-in reply is the same whether or not the address has an account, so
  delivery failures appear only in the API log.
- The web client should read the token from `/auth/confirm#token=…`, remove
  the fragment and ask for confirmation before sending `{"token":"…"}` to
  `POST /v1/auth/confirm`. The link works once. Asking for another one does not
  end it, but using one ends the person's other sign-in links. First-time users get their
  own workspace unless accepting an invitation. Invites preserve existing roles.
- Sign-up is invite-only. `OPENCLAY_SIGNUP_EMAILS` lists the addresses that may
  create their own workspace, separated by commas. Use `*` to let anyone sign up.
  It starts empty, so add your own address first. Members and people with an
  invitation can always sign in. Others get no email.
- `OPENCLAY_ADMIN_EMAILS` lists the people who run the server, separated by commas.
  They get an Invite customers page in the account menu. Each company they invite
  starts its own workspace, named after the company, and needs no place on the
  sign-up list. The routes are `GET /v1/customers`, `POST /v1/customers` and
  `POST /v1/customers/cancel`. It starts empty, so nobody has the page.
  A website can pass on people who ask for an invitation with `POST /v1/invite-requests`
  and `{"email":"…","wants":"…"}`. They wait on the same page to be approved or
  declined, and are deleted after 12 months. A second request from the same address
  does not change the first. Each visitor may ask five times in ten minutes. For that,
  the website must say who is asking: set `OPENCLAY_WEBSITE_TOKEN` to a long random
  value here, and send it from the website's server as `X-Website-Token`, with the
  visitor's address in `X-Visitor`. Without it, all visitors count as one.
- Owners can use `GET /v1/members`, `DELETE /v1/members/{user_id}`,
  `GET /v1/invites` and `POST /v1/invites/cancel` with `{"email":"…"}`. Removing a
  member ends their sessions, access keys and connected agents at once.
- An owner can let the company sign in with its own OpenID Connect provider, such
  as Okta, Microsoft Entra ID or Google Workspace. Set it up under Company login in
  the account menu, or send `domain`, `issuer`, `client_id` and `client_secret` to
  `PUT /v1/company-login`. Register the returned `callback_url` with the provider.
  Add the returned DNS TXT record and call `POST /v1/company-login/verify`: nobody
  can sign in this way before that. Keep the record, because another workspace can
  claim the domain once it is gone. People from the domain join as members, never
  as owners, and get a session for that workspace only. After one successful
  sign-in, `PATCH /v1/company-login` with `{"required":true}` makes it the only way
  in for members. Owners can always sign in by email. Use your own tenant's issuer
  with Entra ID, not `common`, and add the `email` claim to its ID token. If the
  provider does not send `email_verified`, an owner's first company sign-in must be in
  a browser where they are already signed in by email. To remove
  someone for good, remove them at the provider too.
- `GET /v1/workspaces` lists the signed-in user's memberships. Send
  `{"workspace_id":2}` to `POST /v1/workspaces/switch` to rotate the session.
  `POST /v1/auth/logout` revokes the session and clears the cookie.

Keep OAuth callback query strings out of access logs. Configure request limits
for public sign-in routes at the ingress before exposing the service.

### OAuth for MCP clients

For hosted sign-in, set `OPENCLAY_MCP_URL` on the API and MCP server to the
same exact HTTPS resource URL, including `/mcp`. Set the MCP server's
`OPENCLAY_AUTH_ISSUER` to the web origin in `OPENCLAY_ORIGIN`. Route
`/.well-known/oauth-authorization-server`, `/register`, `/authorize`,
`/token` and `/revoke` on that origin directly to the API. Keep the regular
`/api` proxy for sign-in. Apply request limits to public endpoints.

Register HTTPS callback URLs (loopback HTTP is allowed for native clients).
Request the authorization code grant, plus the refresh token grant if needed.
Public clients specify `token_endpoint_auth_method=none`. Confidential clients
can use HTTP Basic or a POST secret. Use S256 PKCE and include the exact
`resource` on authorization, token and refresh requests. The user signs in
and confirms the named workspace. Consent grants both read and write access.

Codes expire after two minutes. Access tokens last up to 15 minutes. Refresh
tokens rotate with each exchange and the grant expires after 30 days. Reusing a
consumed code or refresh token revokes the grant. Clients should replace both
tokens atomically and send the current token to `/revoke` when disconnecting.

### Company research

POST to `/v1/tables/{table_id}/research` with
`{"name":"employees","input_field":"domain","prompt":"Employee count","waterfall":["apollo","hunter","pdl","web"]}`.
The first provider with a usable answer wins. A missing fact or wrong type
advances to the next provider. A provider with no saved key or no price is
skipped, unless none of them can be used. Rejected keys, billing and transport
errors stop the attempt. The evidence identifies the winner and cell cost includes all
attempts. Company fields include employee count, industry, location and
funding. Set `apollo` and `hunter` in `OPENCLAY_PRICES` to USD per match
based on your plan. Test mode uses deterministic company fixtures.

### Partner API

The [OpenAPI document](openapi.json) describes the versioned routes. The API serves
the same spec at `/openapi.json`. Use `Authorization: Bearer <workspace key>`.
Legacy routes still work. Use `limit` (1–500, default 100) and `offset` on
versioned collections and grid rows. Continue with the `X-Next-Offset` header
until it disappears. Versioned errors include `code`, `message` and `detail`.
Each API process allows 120 requests per minute per access key by default.
Set `OPENCLAY_KEY_RPM` to change it. A 429 includes `Retry-After` in seconds.

For writes, send a unique `Idempotency-Key` (1–160 printable ASCII characters).
Retry with the same access key, method, path, query string, content type and
body within 24 hours. The API encrypts the response, including any one-time
credentials, and returns it on identical retries. For example, a client key
returned by `POST /v1/clients` remains in that encrypted record for the replay
window. The replay store uses the same master key as provider credentials.
A 409 indicates changed input,
a pending write or an unknown outcome after interruption. Check the result
before issuing a new write. Expired records are pruned on subsequent writes.

Use an owner key to PUT `{"test_mode":true}` to `/v1/settings` in a dedicated
test workspace. Research and judgement use repeatable synthetic data at no cost,
CRM and Slack sends are simulated, and webhook delivery remains active. Finish
active runs before switching modes. Switching preserves existing rows and history.
Rerun the table to calculate results with the new providers.

Register a receiver with `POST /v1/webhooks` and a body such as
`{"url":"https://example.org/events","events":["run.finished","run.paused","alert.raised"]}`.
Save the returned secret. Verify `X-OpenClay-Signature` against `sha256=`
followed by the hex HMAC-SHA256 of the timestamp header
(`X-OpenClay-Timestamp` in Unix seconds), a literal dot and the raw request body
using the UTF-8 secret. Compare in constant time, reject stale timestamps and
deduplicate by event ID. The worker sends JSON with `id`, `type`, `created_at`
and `payload`. Return 2xx to acknowledge. The worker retries after 30, 60,
120 and 240 seconds. GET `/v1/webhooks/{id}/deliveries` for the attempt log.
POST to `/v1/webhooks/{id}/deliveries/{delivery_id}/replay` for a fresh delivery.
DELETE `/v1/webhooks/{id}` removes the receiver and its history.

### Recipe blame

GET `/v1/tables/{table_id}/runs` to find completed runs with `has_snapshot`
and a shared column ID. POST to `/v1/tables/{table_id}/blame` with
`{"before_run_id":10,"after_run_id":12,"column_id":4,"metric":"passed"}`.
Use `passed` to count true results or `filled` to count present values, including
false and zero. The response gives both counts, their difference, the number
of rows that changed, up to 20 example row IDs and the changes that reproduce
the later result for every compared row. A flat total can hide a different set
of qualifying rows.

The comparison replays formulas and their parameters, including segment
rules. It removes changes until removing any one remaining change breaks the
match. More than one explanation can fit. A change marked `observed` represents
stored provider or model results. Its `fields` list reports associated recipe
edits without assigning causality to a particular edit. Replay never contacts
providers or changes live cells.

Choose two completed table runs in the same provider mode that include the
column. Only shared rows with identical input values are compared. The response
counts excluded rows. Runs completed before snapshot recording, incompatible
replays and comparisons that exceed the work limit return 409. Use two newer
runs or compare smaller selections in these cases.

### Client workspaces

With authentication on, use an owner session or owner access key in the parent
workspace. `POST /v1/clients` accepts `{"name":"Acme","monthly_cap":"50.00"}`.
Save the returned client token immediately. Use it for the client's tables,
runs and provider keys (`/keys`). The creator can also switch to the client
workspace in a session and rotate its access keys. The parent can list clients
with `GET /v1/clients` and read or PATCH a name or cap at `/v1/clients/{id}`.

`GET /v1/clients/{id}/usage?month=2026-12&format=csv` reports calls, settled
spend and open reservations by column name and provider. Omit either parameter
to use the current UTC month or JSON. A run pauses with `monthly cap` before
the next paid call could exceed the cap, including reservations from other
tables and previews. Resume after raising the cap or starting a new month.
An ambiguous run charge stays reserved until receipt resolution. Ambiguous
preview calls count at their ceiling. Deleting tables preserves usage.

To distribute a reasoning column, POST a normal reasoning body to
`/v1/shared-recipes`, then PUT `{"params":{"threshold":500}}` to
`/v1/shared-recipes/{recipe_id}/clients/{client_id}` to override a declared
default. Use the client key to POST to
`/v1/tables/{table_id}/shared-recipes/{recipe_id}`. Each installation creates
a versioned snapshot which supports the usual per-segment rules. Changing
the assignment affects future installations only.

### Workspace integrations

In hosted mode an owner session manages destinations. Local mode uses the
default workspace. Save a destination with `PUT /v1/integrations/{provider}`.

| Provider | JSON fields |
|---|---|
| `hubspot` | a HubSpot service key as `token`, with read and write access to companies (`crm.objects.companies` and `crm.schemas.companies`) |
| `salesforce` | the org's address as `instance_url`, and an app's consumer key and secret as `client_id` and `client_secret`. Turn on the app's Client Credentials Flow and choose the user it runs as. Saving checks the sign-in |
| `pipedrive` | your company's address as `instance_url`, such as `https://yourcompany.pipedrive.com`, and a personal API token as `token` |
| `attio` | an access token as `token`, which can read and write records and read object configuration |
| `slack` | `webhook_url` and an optional `events` array |

List masked destinations with `GET /v1/integrations`. Remove one with
`DELETE /v1/integrations/{provider}`. Credentials use the backend encryption
key and are scoped to the workspace.

The **Export** page sends answers to a connected CRM: choose the columns, where each
one goes and which rows. Members can also send results with these POST requests.
The optional `only` field names a column whose value must be true.

| Endpoint | JSON fields |
|---|---|
| `/v1/tables/{id}/push/hubspot` | `mapping` from column names to properties, optional `domain_field`, `only`, `create_properties` |
| `/v1/tables/{id}/push/salesforce` | `mapping` from column names to Account fields, optional `domain_field`, `only` |
| `/v1/tables/{id}/push/pipedrive` or `/attio` (owner session) | `mapping` from column names to field keys, optional `only`, `id_field`. Sends up to 25 rows a call: send `next_cursor` back as `cursor` until it is null |
| `/v1/tables/{id}/notify/slack` | Optional `only` and `show` (list of column names) |

Slack event notifications default to off. Include
`"events": ["run.finished", "alert.raised"]` when saving a webhook to
subscribe to future events. A worker sends summaries after commit with
up to five attempts. Delivery may repeat if the worker stops after sending.
Replacing or deleting a webhook discards its pending notifications.

### Send email from your own mailbox

The **Email** tab does everything below in the app. An owner connects up to 20 mailboxes
in a browser session with `POST /v1/mailboxes`. Set `OPENCLAY_ORIGIN` to the public HTTPS web origin first,
because an unsubscribe link leads to it.

```json
{"host":"smtp.gmail.com","port":465,"username":"you@example.com","password":"your app password",
 "from_address":"you@example.com","from_name":"Your Name","postal_address":"1 Main Street, City","daily_limit":40,
 "imap_host":"imap.gmail.com"}
```

Use port 465 (TLS) or 587 (STARTTLS is required). The server must be public.
Omit `password` later to keep the saved one for the same server and username.
`imap_host` is where replies arrive, read over TLS on port 993 with the same username
and password. Follow-ups and results need it, and Gmail's is filled in for you.
`opt_out` is `link` (the default) or `reply`, which ends each email with 'Reply "stop"' and no
link. It needs `imap_host`. Emails already approved keep their wording.
Change, remove or list mailboxes at `/v1/mailboxes`. `/v1/mailbox` is the first one.
`POST /v1/mailboxes/{id}/test` sends a test email to the from address only, then checks that
the incoming mail server can be opened.

For Gmail, turn on 2-Step Verification, create an app password at
[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) and
use it as the password. Some work accounts and accounts with Advanced Protection
cannot create one. Changing the Google password revokes it.

1. `POST /v1/tables/{id}/emails/preview` with `row_ids`, `subject`, `body` and either
   `recipient_field` or `recipient_column_id` (a contacts column, first contact per row).
   Use `{{field}}` for input fields and columns, and `{{contact.name}}`,
   `{{contact.first_name}}` and `{{contact.title}}` with a contacts column. The
   response has every rendered email and the reason for each skipped row. An email's
   `outdated` names the columns it uses whose answers are out of date, and `weak` those
   whose proof the checker rejected.
2. Repeat the same body with the returned `approval` to `POST /v1/tables/{id}/emails`.
   A changed table, message or sender returns 409 and needs a new preview.
   With authentication on, this requires a browser session.
3. Follow progress with `GET /v1/tables/{id}/emails?status=queued`. Cancel with
   `POST /v1/tables/{id}/emails/cancel` and optional `email_ids`.

Add up to four `follow_ups`, each with `wait_days` and a `body`, to steps 1 and 2. They
go out in the same thread, each counted from when the one before was sent. Right before
sending one, the worker looks in the mailbox, including spam and deleted mail, for
anything from that person or any answer to the thread. A reply, an automatic reply or a
bounce cancels every email still queued to them. A reply from another address counts
only if it links to the thread, as mail programs normally do. If the mailbox can't be
opened, the follow-up waits. Nothing in the mailbox is changed, marked as read or saved.

Emails are shared between the mailboxes by their daily limits. Send `mailbox_ids` to choose
some of them. A thread stays on the mailbox that started it.

To compare two first emails, add `second` with its own `subject` and `body`. Half the
people get each one, mixed evenly over the mailboxes, with the same follow-ups. Nobody gets both.

`GET /v1/tables/{id}/campaigns` has the results of each approved batch: people sent to, replied,
bounced and unsubscribed, for each version. The worker looks for replies every 30 minutes, for
30 days after the last email of a thread. It reads who a message is from, its subject and what it
answers. It reads the text only of messages from people you emailed or in answer to your emails, to see
whether they ask to stop, and of a mail server's failure notices. None of it is saved. Automatic replies don't count. When it finds a reply or
a bounce, it cancels what is still queued to that person. `replies_visible` is false when a
mailbox has no `imap_host` or was disconnected.

The worker sends one email per mailbox at a time, at least 60 seconds apart,
within the limit for any 24 hours. Temporary refusals are tried up to four times.
`unknown` means the connection was lost after the email may have been accepted. It is
never sent again. If the server refuses the sign-in, the queue waits and the mailbox
shows an `error` until the owner saves or tests it successfully.

A reply that begins with "stop", "not interested, please stop", "unsubscribe me from this list" or similar is an
opt-out, whichever way the email offered. It counts as unsubscribed and not as a reply. Other wordings
count as a reply, so read your replies too. Replies are no longer checked once their mailbox is disconnected.

Opt-outs cover the whole workspace. Manage them at `/v1/opt-outs`. Only an owner's
browser session can remove one. When someone
replies, `POST /v1/emails/replied` with their `email` cancels their queued emails.
Unsubscribe links use the backend encryption key, so losing it breaks links already sent.
In test mode, emails are recorded as test sends and no connection is opened.

The app's own sign-in emails are separate and use `OPENCLAY_SMTP_*`. For
[Resend](https://resend.com/docs/send-with-smtp), verify a domain, then set the host to
`smtp.resend.com`, port to `465`, user to `resend`, password to a Resend API key
and `OPENCLAY_SMTP_FROM` to an address at that domain.

## Local development

Only the web and API ports bind to localhost. PostgreSQL uses a named volume
and a development password. Set `POSTGRES_PASSWORD` before first launch to
override it. Keep this unauthenticated stack local.

Run `docker compose exec api python -m pytest` to test. Stop with `docker compose down`.
Rebuild after changes. For Python development outside Compose, use Python 3.12,
install `requirements.txt`, and set `DATABASE_URL` to a
`postgresql+psycopg://` URL for a local development database.
Run `alembic upgrade head` from the repository root.

## CSV API

Send JSON to `POST /tables/import` to create a table. For example, in the
[interactive API docs](http://localhost:8000/docs), use this request body.

```json
{
  "name": "Companies",
  "csv_text": "Company,Site\nExample,https://www.Example.org/\nOther,example.org\n",
  "mapping": {"Site": "domain", "Company": "name"},
  "row_key_field": "domain",
  "key_type": "domain"
}
```

Map CSV headers to input names. Choose one mapped input as the row key.
The response includes the table ID, inserted count, duplicate line numbers
and invalid rows with reasons. Line numbers include the header and refer to
the last physical line of a record. The first valid row wins. The original
input is preserved while the domain key is normalized. Domain mode defaults
on for fields named domain, website or url. Use `"key_type": "text"` to
compare trimmed case-sensitive text instead.

- Send the same shape to `POST /tables/{table_id}/import` to append new
  keys. Keep the mapped fields and key consistent. Existing rows are skipped.
- Download `GET /tables/{table_id}/export` for inputs and the latest result
  per column, with missing results blank. Text that could be interpreted as
  a spreadsheet formula is prefixed with an apostrophe.
- Imports accept up to 10 million characters and 256 mapped columns.
- Files can use commas, semicolons or tabs. Commas are used whenever they split
  the header.
- When no row can be added, no table is made, and the refusal says why. A file
  with only headers still makes an empty table.
  A malformed header, mapping or quoting rejects the request. Bad row widths
  and invalid keys are reported alongside successful rows.

## Provider setup

Use the default configuration only on a trusted local machine.
Outside Compose, generate a Fernet key once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
in a Python environment with the project dependencies. Store it securely as
`OPENCLAY_ENCRYPTION_KEY` in the backend environment and keep a backup separate
from PostgreSQL. Restart the services after configuration changes. Losing the
encryption key makes saved credentials unreadable.

Open **Keys**, choose a provider, paste your key and select **Save key**. The list shows masked values. For the equivalent API call, send `POST /keys` with fields `provider` and `key`.
Supported names are `openai`, `anthropic`, `adaption`, `serper`, `youcom`,
`firecrawl`, `zenrows`, `pdl`, `apollo`, `hunter`, `reoon` and `fullenrich`. Use
`GET /keys` to see IDs and the last four characters, then `DELETE /keys/{key_id}`
before replacing a key. Only a workspace owner can add or delete keys. Deleting a key does not revoke it at its provider.

To use models hosted by Adaption, save an `adaption` key and choose that
provider, with a model name such as `glm-5.2`. Adaption lists its prices in
credits.

Web research searches with every search key you save. With both `serper` and
`youcom`, results are merged: pages found by both services, or on the company's
own site, are read first. If the first three pages don't answer the question,
up to three more are read. When a page can't be opened directly, You.com reads
it instead, unless the site asks automated readers to stay away. If You.com
can't read it either, Firecrawl and then ZenRows are tried, each only with a
saved key and a price. Neither is asked to solve CAPTCHAs or use anti-bot
proxies. Firecrawl is skipped for PDFs and for LinkedIn, Instagram, TikTok and X,
where it charges more than one page. Each service has its own line in usage
reports. A backup is skipped when the cell budget would no longer cover the answer.

For another compatible chat endpoint set `OPENCLAY_OPENAI_BASE_URL` to a trusted
API root including the version path. Use a separate deployment for each
compatible endpoint. For local Ollama on Docker Desktop use
`http://host.docker.internal:11434/v1` without saving an OpenAI credential.

Common models and services have a price built in, listed in `shared/prices.py`. It is
the public price on 2026-12-28, for the smallest paid plan where that matters. Adaption
prices are in credits, and one credit is counted as $1. If you pay a different price,
or use another model or server, set it in `OPENCLAY_PRICES`, a JSON object with only
the prices to add or change. Use USD per million tokens for
`provider/model/input` and `provider/model/output`, USD per search for
`serper` and `youcom`, USD per page for `youcom.page`, `firecrawl.page` and
`zenrows.page`, and USD per company match for `pdl`. A search service without a
price is not used. Example for a free local model named demo only,
`{"openai/demo/input":0,"openai/demo/output":0}`. Use `null` for a service that must
not be used, such as `{"zenrows.page":null}`. Apollo and Hunter have no price built in,
because theirs depends on your plan. Firecrawl charges one credit per page and
ZenRows five, because pages are rendered with JavaScript. Missing prices stop
requests before dispatch. These are local cost estimates, independent of provider billing.

Adaption allows 25 requests a minute, so its own setting,
`OPENCLAY_ADAPTION_REQUESTS_PER_SECOND`, defaults to 0.4. Raise it if Adaption
raises your limit. FullEnrich is held to its limit of 60 a minute. `OPENCLAY_REQUESTS_PER_SECOND` defaults to two per credential per worker
process. Cache entries are shared through PostgreSQL. Search results and
robots rules expire after one hour, other results after 24 hours. The worker
erases expired results every five minutes and keeps only their cost. Provider
results can contain sensitive business data. Protect the database and backups.
The page reader accepts public HTTP(S) pages on default ports, checks robots
rules and rejects redirects, oversized responses and pages without static text.

## Running cells

For tables with configured columns, send `POST /tables/{table_id}/runs` with
`{"budget": 1, "cell_budget": 0.05}` in USD. Optional `row_ids` and
`column_ids` select a subset. Dependencies are included automatically.
Use `GET /runs/{run_id}` for status, completed, skipped, unsupported and
failed counts, spend, the pause reason and
[why answers failed](docs/integration/run-choices.md#why-answers-failed).
Call `POST /runs/{run_id}/stop`
or `POST /runs/{run_id}/resume` between cells. Resume accepts replacement
limits. By default, more than five failures or unsupported results in
the first ten jobs of a column pauses the run. Adjust `sample_size`
and `failure_threshold` when starting it.

The supervisor plans 250 rows at a time. By default eight cells can run concurrently per worker process. Set
`OPENCLAY_WORKERS` to choose between 1 and 32. Use `OPENCLAY_PROVIDER` and
`OPENCLAY_MODEL` to set the model defaults. `OPENCLAY_CHECKER_PROVIDER` and
`OPENCLAY_CHECKER_MODEL` can name a second model that checks the default model's
answers. A column can choose its own with `checker_provider` and `checker_model`.
Costs are reserved before requests
and reconciled on completion. A lost paid response pauses the run.
Check the provider's records, then use `POST /runs/{run_id}/resolve` with
the reported `job_id`, `step` and an `outcome` of `charged` or `not charged`.
Resume to mark that cell failed and continue without repeating the request.
A charged resolution accounts for the reserved amount.

### Work contacts

POST `{"name":"sales","input_field":"domain","role":"Head of Sales","providers":["hunter","apollo"],"limit":2}`
to `/v1/tables/{table_id}/contacts`, then start a table run. The first provider
with named contacts at the requested domain wins. Choose one to five results.
To change the job title, providers or options later, PUT the same body to
`/v1/tables/{table_id}/contacts/{column_id}`. The people already found stay
until the next run.
Without `providers`, only Hunter is used. Name `apollo` yourself if your agreement
with Apollo allows this use.
Set `hunter.contacts` per email returned and `apollo.contact` per person match
in `OPENCLAY_PRICES`. Apollo search precedes each batch of matches. The
result includes the provider's confidence score or verification status.
Hunter's batch charge is attributed to the first result. Only selected work
contact fields are kept in workspace results, receipts and the provider cache.

Two options are off by default. Each uses your own key for that service.

- `"verify_emails": true` checks each found email with Reoon and adds
  `email_status`: `valid`, `invalid`, `risky` or `unknown`. An `invalid` address
  is not emailed from the contacts column. A failed check, or
  a missing key, keeps the contact as `unknown`. Set `reoon` to the USD price
  per check. Unknown results are free.
- `"mobile_numbers": true` looks up each contact with FullEnrich and adds
  `mobile` and `mobile_status`: `found`, `not found` or `unknown`. Set
  `fullenrich.mobile` to the USD price per number found, which is ten FullEnrich
  credits. Nothing is charged when no number is found.

FullEnrich takes a minute or more and asks for at least five minutes between
checks, so these cells finish five minutes or more after they start. The run
stays open and other cells continue. The full price for every contact is held
until the answer arrives, so `cell_budget` must cover it. After an hour the numbers become `unknown` and the full price is
counted. A scenario refresh can't wait that long, so run the column first.

To check emails you already have, add a research column with `"source": "reoon"`
and the email field as `input_field`. Disposable addresses and spam traps count
as `invalid`. Catch-all domains, shared inboxes and full inboxes count as
`risky`. Badly written addresses are marked `invalid` without a paid check.

### Company lists

POST filters such as `{"industry":"software","location":"London","employees_min":20,"funding_min":10000,"page":1,"limit":25}`
to `/v1/company-search/preview`. Set `apollo.search` in `OPENCLAY_PRICES` to
the USD price per page. A preview spends nothing. POST to `/v1/company-search`
with the same filters in `search`, the returned `preview_id`, a `budget`
and an optional table `name`. Each request fetches one page of up to 100
companies. Supply a domain-keyed `table_id` to append later pages. Duplicate
and invalid domains are skipped. Test mode uses synthetic companies.

### Source checks

Set `checker` to true on a research column to send the question, typed answer
and quote to a separate model call. This uses the selected model and the
same run, cell and workspace limits. Test mode uses a synthetic verdict.
Read `evidence[].check` in cell history for the flag, reason, provider, model
and checker cost. A negative or malformed verdict flags the answer for review.
The table then labels it “weak proof”, along with any rule that uses it, and does
not highlight it as a match. Open the answer to read the checker's reason. The
original result and quote stay visible.

In **Add column**, web research has a **Check the proof** box. It starts ticked.
Untick it to save the cost. An answer without the label may never have been
checked. A check evaluates support in the supplied quote and does not establish
that the source is correct.

### Scheduled refreshes

PUT `{"frequency":"daily","column_ids":[1],"budget":"5","cell_budget":"0.25","alert_if":"new > old"}`
to `/v1/tables/{table_id}/schedule`. Choose daily or weekly. Omit column IDs for
all columns or the formula for any change. GET or DELETE the same path to
inspect or cancel. The first run is due one interval after saving. Busy tables
and schedules saved in a different provider mode are deferred. Resave the
schedule after changing modes to confirm the new spending policy.

Only rows missing a selected result or dependency, or with a result at least
one interval old, are scheduled. Refreshes bypass stale cached answers and
reuse the normal budget and monthly cap checks. GET `/v1/tables/{table_id}/alerts`
to read change references. Subscribed webhooks and Slack receive
`alert.raised` through the event queue. Initial values do not raise alerts.

Add `"signals":[{"column_id":1,"kind":"funding"}]` to watch a column for one kind of event,
with one alert per event and a source for each. `funding`, `hiring` and `news` work on
company research. `question` works on a yes or no question to the web. It alerts when the answer becomes yes,
unless the cited passage is dated more than 90 days ago.

The others need a contacts column with Apollo. `job_change` follows each person already found.
`promotion` does too, but alerts only when the new title at the same company is more senior.
`new_hire` looks for people in the column's role. The first check only notes who is there.
Later checks pay to look up new people, at most the column's `limit` at a time, and add those who
joined the company in the last 90 days. A person without a start date is not reported.

### Templates

The Templates page lists ready-made columns, such as company size, open jobs
or an opening line. Open one to see its columns, choose the field that has the
company website, and add it. Adding is free, and a run is started separately.

Each file in [recipes/](recipes/) is one template. To contribute one, add a
file with a `title`, an `about` line, a `group` from `GROUPS` in
`api/templates.py`, and columns whose names no other template uses. Read them
all at `/v1/templates`. POST `{"mapping":{"domain":"website"}}` to
`/v1/tables/{table_id}/templates/{template_id}` to add one. An optional
`instructions` object rewords what the AI is asked, by column name.

### Portable recipes

GET `/v1/recipes` for the same templates as YAML, for tables with a
`domain` field. POST a starter's `yaml_text` in a JSON object to
`/v1/tables/{table_id}/recipe`. Import validates the entire file, including
dependencies, before adding columns. Start a run separately. GET the same
table path to download YAML with definitions and segment overrides.

Files use version 1 and accept up to 100 columns and 250,000 characters.
Use plain YAML without aliases or explicit tags. The file contains prompts
and parameters. Inspect those before sharing. Row data, observations, saved
credentials, schedules and workspace IDs are excluded.

### Table builder

POST `{"goal":"Find software companies with 50 to 200 employees hiring engineers and the head of sales"}`
to `/v1/builder/preview` to inspect a proposal without creating anything.
The local parser recognizes headcount ranges, funding, industry, headquarters,
hiring and common leadership roles. Each other condition it can separate, such
as "using HubSpot" or "based in Berlin", gets its own yes or no web question
with its own proof, so a goal with more conditions costs more to run. A goal
that only makes sense whole, such as one with "or" or "not", stays one
question. Check the proposed fields and formula before creating the
table. The parser does not infer every qualification from free text.

POST the same `goal`, returned `preview_id`, an optional `name` and a list of
`domains` to `/v1/builder`. This creates a table, deduplicates the supplied
domains and installs the columns. A separate budgeted run populates results.

For an optional model proposal include `"use_model":true`, a USD `budget`
and optionally a `provider` and `model` on the preview request. This sends
the goal to the selected provider and records a workspace receipt before
dispatch. The default budget is zero. Test mode uses a synthetic recipe.
The response includes `receipt_id`, `cost` and `source`. Invalid model output
falls back to the local proposal and retains any actual provider cost.
Provider failures return an error. A lost response is counted at the
reserved ceiling. Creation uses the exact saved proposal in the same
workspace and mode without asking the model again.

### Filter, sort and save views

Above the table, choose **Add filter**, then a column, a rule and a value. Rows
must match every filter. Click a heading to sort: smallest or A first, then
largest or Z first, then back to the order added. Empty cells always come last.

Imported fields are text. If a field holds plain numbers, such as 430, you can
filter it by number. If at least half of its filled values are plain numbers, it
also sorts by number. Values such as 1,200 or 51-200 are not plain numbers, so
number filters skip them and sorting by number puts them last.

**Save as a view** keeps the filters and the order under a name. Everyone in the
workspace can use, change and delete a view. A view always shows the current
rows, and deleting one never deletes rows. Filters do not change what **Email**,
**Reports** or **Ask** use. A run uses them only if you choose
[the rows that match](#choose-what-to-run).

With a filter on, **Export** offers two files: the matching rows, in the order
on the Grid, or every row. Both include hidden columns. A live Google Sheet
always holds the whole table. Agents use the same views through the API. See
[table views](docs/integration/table-views.md).

### Plan the research from a goal

**Start a list** asks **What are you looking for?** Write it in your own words, such as
“companies with at least 200 employees that sell to hospitals”, then bring in your
companies. You get a plan with one line for each thing to find out. The box is
optional. A table without columns also has a **Plan the research** button.

Check every line, because the suggestion is only a starting point:

- **Employees and funding** come from a field in your file, company data or the web,
  with a lowest and a highest number. A field in your file is free. Values such as
  `1,200` or `$40` are read as numbers. Values such as `51-200` stay blank.
- **Industry and location** come from the same places and are only shown.
- **Yes or no questions** are answered from the web, with proof. Each one must be
  yes, must be no, or is only shown.

The lines that count make a rule, which is saved as the column `fit`. **Use this
plan** saves all the columns or none, and starts no run. It stays off while a line
cannot run, and says why, for example that a key or its price in `OPENCLAY_PRICES` is
missing. Company data asks only the services that have a key and a price when you
save the plan. A plan that is not saved yet is lost when you reload the page.

### Check email addresses and find people

**Add column** has two forms for people:

- **Check email addresses** asks Reoon about the addresses in one field of your file.
  The answer is `valid`, `invalid`, `risky` (it may work, such as a shared inbox) or
  `unknown`. Blank and badly written addresses cost nothing. It can also add a yes or
  no column such as `can_email`, so that **Where can_email is yes** on the Email page
  leaves out invalid, blank and unchecked addresses.
- **A person at each company** asks the web who has a job, such as Head of Sales. You
  get one name for each company with its proof, and no email address. Some stay blank.

Adding a column is free. Checking addresses needs a Reoon key. Finding a
person needs the same keys as other web questions.

A column with people that was made through the API shows names and job titles. Choose
an answer to see the email address and its status. These answers cannot be corrected
on the page, because that would replace the whole person.

### Choose what to run

**Start run** opens a panel where you choose what to run and see the price first.
Nothing is spent until you choose **Start now**.

- **Which rows:** every row or, if you start from the Grid with a filter on, the
  rows that match.
- **How many:** all of them, or the first ones in the order they were added.
- **Which answers:** all, only empty ones, or only ones whose last try failed.
  With all, an answer that is up to date is not redone. With the other two, the
  first 10 rows are the first 10 that need it. An answer that is missing a fact it
  needs did not fail, so choose empty ones to try it again. A column can also run
  only on some rows: see **When it runs** on its settings under **Columns**. Rows
  that do not fit are skipped for free. Empty ones stay empty, so choosing empty
  ones, or the first 10 of them, picks them again each time. Agents set this as a
  [run condition](docs/integration/run-choices.md#saved-run-condition).
- **Which columns:** every column, including hidden ones, or the ones you tick.
  Facts that a ticked column needs run too.

The price is an estimate. **About** uses your prices and what each AI model has
cost here on average. **Roughly** means that an AI model has not been paid for
here yet, so the price is a guess from your set prices, and the real cost can be
higher. If the price is not known, a price in `OPENCLAY_PRICES` or a search key is
missing. Add it first, because cells without a price can fail. If a column runs
only on some rows, the price can change, because answers found during the run can
make more rows fit. A run still pauses at your budgets, or a little before them.
See [choosing run scope](docs/integration/run-choices.md) for the API.

### Import from Clay

[Download the desired Clay view as CSV](https://university.clay.com/lessons/download-as-a-csv-clay-101).
POST a JSON object with `csv_text` and optional `name` to
`/v1/import/clay/preview`. Review the fields and row count, then POST the
same body to `/v1/import/clay` to create a table. Duplicate headers get
numbered suffixes. Blank headers receive positional names. The generated
`clay_row` key keeps multiple contacts from one company. To deduplicate,
supply an exported column's preview name as `key_field`. The first value
wins and the report lists skipped CSV lines.

The importer preserves values as text inputs, including quoted multiline
fields and leading zeros. It cannot reconstruct hidden data or Clay automations.
No provider requests, schedules or runs start during import.

For company enrichment or contact lookup, select the exported domain field
as `input_field`. A URL such as `https://www.example.org/about` is looked up
as `example.org`. The original text stays in the table. Invalid domains
mark the cell unsupported without calling providers.

### Correct an answer

PUT `{"value":150,"reason":"Confirmed by phone"}` to
`/v1/tables/{table_id}/cells/{row_id}/{column_id}/correction`. A correction
must match the answer type. The reason is optional. DELETE the same path
to restore the first answer and allow refreshes. The cell history stores
the author, time and original answer. Local unauthenticated edits use
the author `local`. Simulate and scheduled runs respect pinned answers.
GET `/v1/tables/{table_id}/accuracy` counts active corrections among
currently answered cells. An uncorrected answer may still be wrong.

### Similar judgments

GET `/v1/tables/{table_id}/cells/{row_id}/{column_id}/similar` returns up
to 20 peer answers from the workspace for the same reasoning column name.
It matches stored `industry` and `employees` facts. Headcount bands begin at
0, 11, 51, 201, 501, 1,001 and 5,001. Add `"use_examples":true` to a prompt
column depending on both facts to include up to three corrected examples
from the same recipe version in new judgments. Only industry, headcount and
the corrected boolean enter the metered prompt. Existing answers stay cached.

### When Simulate falls short

Add a positive integer `target_count` to POST `/v1/tables/{table_id}/simulate`.
The summary includes options when the result is below target. A threshold
option identifies a single change and the exact rows gained from known facts.
For literal thresholds, use the returned formula and set its trial variable
to the proposed value. A research option lists outstanding rows, without
assuming they will qualify. Its cost expects the first usable service of each
column to answer, like a [run estimate](docs/integration/run-choices.md).
Unknown costs and model judgments return null. The accept option
keeps the current result. Generating options never calls a provider.

Research in a scenario follows each column's saved condition, like a run. A row
whose fact was skipped, failed in its last run or was not found lists it under
`unanswered` instead of `missing`. It does not qualify, `summary.unanswered`
counts it, and applying the scenario clears its old answer. Undo restores it.

### Simulate tipping points

For numeric comparisons, `summary.tipping_points` reports an inclusive
minimum and maximum that preserve membership when changing just that
threshold. A null boundary means no observed row constrains that direction.
Each side shows the first change and how many accounts enter or leave.
Whole-number settings against integer facts move in steps of one. Decimal
settings use adjacent representable values. Missing facts and pinned
judgments do not move the boundaries. Repeated parameters and model
judgments do not get a single-threshold recommendation.

### Read-only client reports

An owner session can POST a reasoning `column_id` to
`/v1/tables/{table_id}/reports` to snapshot the accounts that passed.
For text imports set `domain_field` to a domain column. Links default to
seven days. Set `expires_in_hours` from 1 to 720. Share the returned
`/report#...` path on the web app origin. Anyone with the link can read
the snapshot. Only its digest is saved. GET the same endpoint to find IDs,
then DELETE `/v1/tables/{table_id}/reports/{report_id}` to revoke access.
Public responses contain domains, short explanations and source sites or
source categories. Raw provider URLs, prompts and notes stay private.

### API examples and company notes

The [regional suppliers walkthrough](docs/examples/README.md) includes
generated request and response pairs. The [TypeScript client](sdk/README.md)
covers tables, columns, runs, previews and cell history.

PUT `{"text":"Follow up in March"}` to `/v1/account-notes/example.org`
to save a workspace note. GET reads it and DELETE removes it. Grid rows
show `account_note` for domain keys and common domain or website headers
in text imports. Imports, lookups and runs never write notes.

### Share researched accounts with another workspace

1. The receiving owner sends POST `/v1/account-shares/invites` in an owner
   session and passes the returned `invite_code` to the source owner privately.
   A code works once, for 24 hours, and a new one replaces it.
2. A source owner session sends POST `/v1/account-shares` with `table_id`,
   `invite_code`, `row_ids` (up to 500) and `column_ids` (up to 30).
   Select only answers intended for that recipient, including any contact data.
3. Both owners can list invitations and the consent history with GET
   `/v1/account-shares`. The receiving owner accepts via POST
   `/v1/account-shares/{id}/accept`.
4. Authenticated recipients can GET `/v1/account-shares/{id}` for the fixed,
   read-only snapshot. It includes answer values, correction flags, source
   references, dates and web quotes. It gives no access to the source table.
5. Either owner can DELETE `/v1/account-shares/{id}` to decline or revoke.
   This clears the payload and preserves the consent timeline. Source table
   deletion also withdraws access, and deleting rows for good takes them out of the
   snapshot. Revocation cannot erase copies a recipient
   has already saved.

## Licence

Copyright 2026 Arnab Das and Naman Tyagi.

Open Prospect is licensed under the [GNU Affero General Public License, version 3](LICENSE).
You can use, change and sell it. If you change it and let other people use your
version, including over a network, you must offer them your source code under the
same licence.

The TypeScript client in [sdk](sdk) is licensed under [Apache 2.0](sdk/LICENSE), so
you can put it inside software with any licence. The fonts in `web/app/fonts` keep
their own [licence](web/app/fonts/OFL.txt).

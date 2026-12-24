# Open Prospect TypeScript client

Use Node 22 or later. Run `npm ci` and `npm test` in this directory to compile
the client, type-check [the example](example.ts) and run its HTTP contract test.
There are no runtime dependencies.

```ts
import { OpenClay } from "./dist/index.js";
const client = new OpenClay(origin, workspaceToken);
const tables = await client.tables({ limit: 20 });
```

Pass the API origin without `/v1`. Supply a workspace key from your server's
credential store. Keep it out of browser code. The example creates a table
and queues a zero-budget run, so use a test workspace with a running worker.
The client throws on HTTP errors and never retries writes automatically.

Licensed under [Apache 2.0](LICENSE). The rest of the repository uses a different licence.

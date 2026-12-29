import test from "node:test";
import assert from "node:assert/strict";
import { OpenClay } from "./dist/index.js";

test("scopes requests, uses bearer auth, and handles API failures", async () => {
  const calls = [];
  const client = new OpenClay("https://example.invalid/api/", "sample", async (url, init) => {
    calls.push([url, init]);
    return calls.length === 4 ? Response.json({ message: "Unknown table" }, {status:404}) : Response.json({});
  });
  await client.simulate(2, {name:"preview", criterion:{name:"fit", formula:"employees > 50"}});
  await client.history(2,3,4);
  await client.lastTry(2,3,4);
  assert.equal(calls[0][0], "https://example.invalid/api/v1/tables/2/simulate");
  assert.equal(calls[0][1].headers.Authorization, "Bearer sample");
  assert.equal(JSON.parse(calls[0][1].body).name, "preview");
  assert.equal(calls[1][0], "https://example.invalid/api/v1/tables/2/cells/3/4");
  assert.equal(calls[2][0], "https://example.invalid/api/v1/tables/2/cells/3/4/last-try");
  await assert.rejects(client.table(999), /Unknown table/);
});

function capture(responses = []) {
  const calls = [];
  const sdk = new OpenClay("https://example.invalid", "test", async (url, init) => {
    const target = new URL(url);
    calls.push({path:target.pathname, query:target.searchParams, method:init.method,
      body:init.body && JSON.parse(init.body)});
    const result = responses.shift();
    return result instanceof Response ? result : Response.json(result ?? {});
  });
  return {sdk,calls};
}

test("uses encoded queries, explicit confirmations and empty responses", async () => {
  const empty = () => new Response(null, {status:204});
  const {sdk,calls} = capture([{}, {}, empty(), empty(), empty()]);
  const query = {filters:[{field:"city",op:"eq",value:"A&B + 東京"}],sort:[{field:"city"}]};
  await sdk.table(1,{query,limit:2,offset:1});
  assert.deepEqual(JSON.parse(calls[0].query.get("query")),query);
  assert.equal(calls[0].query.get("offset"),"1");
  await sdk.saveView(1,{name:"places",query},2);
  assert.equal(calls[1].method,"PUT");
  assert.deepEqual(calls[1].body,{name:"places",query});
  assert.equal(await sdk.deleteView(1,2),undefined);
  await sdk.deleteColumn(1,4,"staff&confirm=bad");
  assert.deepEqual([...calls[3].query],[["confirm","staff&confirm=bad"]]);
  await sdk.deleteColumnGroup(3);
  assert.ok(calls.slice(2).every(c=>c.method==="DELETE" && c.body===undefined));
  assert.throws(()=>sdk.deleteRows(1,[2],false),/Confirm/);
  assert.equal(calls.length,5);
});

test("follows CRM cursors with only the table ID and totals all batches", async () => {
  const first={table_id:3,inserted:4,updated:1,next_cursor:"opaque+/&"};
  const {sdk,calls}=capture([first,{table_id:3,inserted:2,updated:3,next_cursor:null}]);
  assert.deepEqual(await sdk.importCRM("salesforce",{name:"Accounts"}),
    {table_id:3,inserted:6,updated:4,next_cursor:null});
  assert.deepEqual(calls.map(c=>c.body),[{name:"Accounts"},{table_id:3,cursor:first.next_cursor}]);
  assert.ok(calls.every(c=>c.path==="/v1/tables/import/crm/salesforce" && c.method==="POST"));
  const loop=capture([first,first]);
  await assert.rejects(loop.sdk.importCRM("hubspot"),/repeated cursor/);
  assert.equal(loop.calls.length,2);
  const failed=capture([first,new Response(null,{status:502})]);
  await assert.rejects(failed.sdk.importCRM("hubspot"),/table_id=3/);
  assert.equal(failed.calls.length,2);
  await assert.rejects(sdk.importCRM("../../other"),/Choose/);
});

test("preserves run selections, schedules, group mappings and merge approvals", async () => {
  const {sdk,calls}=capture();
  const selection={first:1,only:"blank",row_ids:[4],column_ids:[2],run_if:[{field:"site",op:"filled"}]};
  const limits={budget:"0",cell_budget:"0"};
  const schedule={...limits,frequency:"weekly",signals:[{column_id:2,kind:"news"}]};
  const merge={keep_id:4,row_ids:[4,6],field:"site",match:"domain"};
  await sdk.estimateRun(1,selection);
  await sdk.startRun(1,{...selection,...limits});
  await sdk.scheduleRefresh(1,schedule);
  await sdk.listAlerts(1,{signal:"news"});
  await sdk.installColumnGroup(1,3,{domain:"site"});
  await sdk.previewRowMerge(1,merge);
  await sdk.mergeRows(1,{...merge,approval:"confirmed"});
  await sdk.updateColumn(1,2,{hidden:false,position:0});
  assert.deepEqual(calls.map(c=>[c.method,c.path,c.body]),[
    ["POST","/v1/tables/1/runs/estimate",selection],
    ["POST","/v1/tables/1/runs",{...selection,...limits}],
    ["PUT","/v1/tables/1/schedule",schedule],
    ["GET","/v1/tables/1/alerts",undefined],
    ["POST","/v1/tables/1/column-groups/3",{mapping:{domain:"site"}}],
    ["POST","/v1/tables/1/rows/merge/preview",merge],
    ["POST","/v1/tables/1/rows/merge",{...merge,approval:"confirmed"}],
    ["PATCH","/v1/tables/1/columns/2",{hidden:false,position:0}],
  ]);
  assert.equal(calls[3].query.get("signal"),"news");
});

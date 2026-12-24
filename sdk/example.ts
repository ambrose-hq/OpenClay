import { OpenClay } from "./index.js";

// Run on a server with a worker active. The example uses only imported facts.
export async function example(origin: string, token: string) {
  const client = new OpenClay(origin, token);
  const {table_id: id} = await client.importCSV({
    name: "Regional suppliers",
    csv_text: "Domain,Count\nnorth.example,430\nsouth.example,150",
    mapping: {Domain:"domain", Count:"count"}, row_key_field:"domain",
  });
  const headcount = await client.research(id, {name:"employees", input_field:"count", source:"input", prompt:"Employee count"});
  await client.reasoning(id, {name:"fit", formula:"employees >= 200"});
  const selection = {only:"blank", first:2} as const;
  const estimate = await client.estimateRun(id, selection);
  if (estimate.estimated_cost === null || Number(estimate.estimated_cost) > 0) {
    throw new Error("Expected a free run");
  }
  let run = await client.startRun(id, {...selection, budget:"0", cell_budget:"0"});
  for (let attempt=0; run.status === "running" && attempt<60; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    run = await client.run(run.id);
  }
  if (run.status !== "completed") throw new Error("Run status " + run.status);
  const {rows} = await client.table(id);
  const history = await client.history(id, rows[0].id, headcount.id);
  const preview = await client.simulate(id, {name:"Broader list", criterion:{name:"fit", formula:"employees >= 150"}, target_count:2});
  return {history, preview};
}

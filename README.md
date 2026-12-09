# SupplyNote

## Connect an MCP client

Start the API with `node server.mjs`, then install `python -m pip install -r requirements-mcp.txt` in a Python 3.10+ environment. In your MCP client's stdio configuration, set the command to that environment's Python and the argument to the absolute path of `mcp_inventory.py`. The tool `ask_inventory` reads from the local API and returns answer text, item context and cited ERP document IDs. Set `SUPPLYNOTE_URL` to use another instance. Try “Which items will run short?”, then pass the returned SKU as context for “When does it arrive?”. The browser assistant exposes the same result fields under **Tool response**.

Run `node evaluation.mjs` to score six labeled questions against the bundled ERP snapshot. The JSON report checks intent, exact cited record IDs and expected answer fragments for each question. It covers follow-up context, an explicit SKU change and an unsupported request. A mismatch exits with status 1. These are regression cases for the sample inventory.

An inventory planning desk where a buyer can spot a shortage, ask when stock will arrive, and inspect the ERP records and execution trace behind the answer.

[Open the interactive demo](https://mohamadmirzaei79.github.io/SupplyNote/)

![SupplyNote inventory planning workspace](preview.png)

## Walk through a shortage

1. Select **Servo drive**. The warehouse starts with 42 units. Sales order SO-2041 commits 60, so the projected balance drops to −18 before the next delivery.
2. Ask **Which items will run short?** Then ask **When does it arrive?** to follow up on the item with the largest shortage. Open PO-1083 to inspect the 48-unit purchase from Vector Motion.
3. Open **Observability** and select a latency bar to inspect its question, intent, routing time, ERP lookup and trace ID. **Run 6 test queries** sends real, labeled requests through the current runtime. The chart shows the latest 24 completed requests in order. The p95 covers the whole page session and measures submission through answer insertion, including the HTTP round trip in API mode.

## Implementation

- **ERP** — The ledger combines on-hand quantities with open sales and purchase order lines. Receipts precede demand on the same day. The public demo ships fictional records for a single warehouse. The sum of peak deficits is an item-level planning indicator, not a simultaneous warehouse shortage.
- **AI chatbot** — A multinomial Naive Bayes classifier trained with scikit-learn routes English questions to shortage, receipt or balance calculations. Responses cite the source records and can carry an item into a follow-up question. Low-confidence matches return a help message. The assistant uses a small intent model and deterministic calculations; it requires no hosted model or API key.
- **Observability** — The browser demo measures each local inference and lookup. In server mode Node.js exposes JSON endpoints and Prometheus counters and a latency histogram at `/metrics`. Histogram values measure answer computation in seconds. Metric labels contain only the intent.

## Run locally

Requires Node.js 22 or newer. No npm install is required.

```sh
node --test test.mjs
node server.mjs
```

Open http://127.0.0.1:8080 for the API-backed desk. To inspect the metrics, send a question in the desk and open http://127.0.0.1:8080/metrics. The public GitHub Pages version runs entirely in the browser.

## Run the AI evidence pipeline

Use a separate Python 3.12 environment. Start the pipeline and Node server in two terminals:

```sh
python -m pip install -r orchestration/requirements.txt
python -m unittest orchestration.test_pipeline -v
python -m uvicorn orchestration.service:app --host 127.0.0.1 --port 8091
```

```sh
SUPPLYNOTE_PIPELINE_URL=http://127.0.0.1:8091 node server.mjs
```

In PowerShell, set `$env:SUPPLYNOTE_PIPELINE_URL='http://127.0.0.1:8091'` before running Node. If you use a custom snapshot, set the same `ERP_SNAPSHOT` on both processes. The pipeline verifies the snapshot hash before ranking evidence.

1. Ask **Which items will run short?** and select the suggested **When does it arrive?** follow-up.
2. The planner applies the previous item context, evaluates the order ledger, and passes its evidence IDs to a Pipecat text pipeline. A Qdrant collection retrieves candidates using normalized hashed word vectors. A second stage ranks them using vector similarity, lexical coverage, item context, and the types of documents relevant to the current intent.
3. Inspect the ranked records and open the Observability tab to see the two stage durations and the Langfuse trace ID when enabled.

ERP quantities and citations come from the planning engine. The reranker prioritizes the evidence shown to the reviewer. The local vectors and reranker use reproducible scoring and require no model downloads. The Pipecat pipeline processes text.

To enable Langfuse tracing, set `SUPPLYNOTE_LANGFUSE=1` and configure `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_BASE_URL` on the Python process. For a compatible self-hosted v3 server, use Langfuse 3.63.0 or later with the Python v4 SDK. Traces contain intent labels, a follow-up flag, candidate counts, and timing. Questions, supplier names, document text, and order identifiers stay local. The HTTP services default to loopback.

## Import ERPNext v16 data

Prepare a JSON object with arrays named `Bin`, `Sales Order` and `Purchase Order`, including each order's child items. See [the importer](import_erpnext.py) for field mapping. It selects a warehouse, uses remaining open quantities in stock units, and moves overdue lines to the snapshot date. Provide the actual export date.

```sh
python import_erpnext.py export.json --warehouse "Central stores" --as-of 2026-03-02 --output local-snapshot.json
ERP_SNAPSHOT=local-snapshot.json node server.mjs
```

An operator of a Frappe/ERPNext v16 Bench can also read a site directly. From the Bench directory, run:

```sh
./env/bin/python /path/to/SupplyNote/import_erpnext.py \
  --site erp.example.local --warehouse "Central stores - CW" \
  --as-of 2026-11-29 --output /path/outside/repo/warehouse.json
```

The direct export reads the selected warehouse, saved bins, and submitted sales and purchase lines using the Bench database connection. Keep exports outside the public repository.

To retrain the bundled classifier, install scikit-learn and run `python train.py`. Its exported vocabulary and log probabilities are shared by both runtimes.

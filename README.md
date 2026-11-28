# RAHBAR: Grounded Academic RAG on Kubernetes

[![CI Pipeline](https://img.shields.io/badge/CI-Passing-2ea44f?style=flat&logo=githubactions)](https://github.com)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-v1.30-326CE5?style=flat&logo=kubernetes)](https://kubernetes.io)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

RAHBAR is a fault-tolerant, grounded question-answering service deployed on Kubernetes over an authentic FAST-NUCES administrative corpus. Standard large language models operate with conversational fluency but lack verifiable factuality, hallucinating outdated or generic policies when asked about university regulations. RAHBAR bridges this gap by decoupling document indexing into a batch-oriented single-writer Kubernetes Job, enforcing temporal metadata filtering against superseded historical rules, validating citations against retrieved passages, and providing guaranteed schema-constrained answers with honest refusal on ungrounded topics.

---

## 1. System Architecture

RAHBAR enforces a strict separation of concerns: **the indexer Job is the sole writer to the vector database, and the replicated API pods operate purely in read-only mode.**

```mermaid
flowchart TD
    User([Student / Client]) -->|HTTP /| Ingress[Kubernetes Ingress<br/>rahbar.local]
    Ingress -->|/| UI[UI Deployment<br/>nginx-unprivileged :8080]
    Ingress -->|/api| API[API Deployment &times;3<br/>FastAPI :8000<br/>HPA 3 to 8]

    UI -.->|calls /api/ask| Ingress

    API -->|1. Check Semantic Cache| Redis[(Redis Cache<br/>PVC 1Gi)]
    API -->|2. Read Passages| Chroma[(ChromaDB StatefulSet<br/>PVC 2Gi :8000)]
    API -->|3. Grounded Prompt| LLM[LLM Provider<br/>Ollama Host / Hosted API]

    IndexerJob[Indexer Job / CronJob<br/>extract, clean, chunk, embed, store] -->|1. Write Chunks & Vector Pin| Chroma
    IndexerJob -->|2. Invalidate Cache| Redis

    ConfigMap[ConfigMap<br/>EMBED_MODEL, TOP_K, RELEVANCE_FLOOR] -.-> API
    ConfigMap -.-> IndexerJob
    Secret[Kubernetes Secret<br/>LLM_API_KEY] -.-> API
```

---

## 2. API Endpoints

The API is served on port 8000 and exposed via Ingress. All requests carry structured JSON logging and propagate `X-Request-ID`.

| Method | Endpoint | Probe / Function | Dependency Policy |
| :--- | :--- | :--- | :--- |
| GET | `/healthz` | Liveness Probe | **Touches no external dependencies.** Returns `{"status": "alive"}` to indicate process survival. |
| GET | `/readyz` | Readiness Probe | Checks Chroma reachability, non-empty collection (`count > 0`), Redis reachability, and compares `EMBED_MODEL` pin against collection metadata. Returns `HTTP 503` on conflict. |
| GET | `/metrics` | Prometheus Metrics | Exposes `rahbar_requests_total`, `rahbar_request_seconds`, retrieval/generation latency, cache hit ratios, abstention counts, and token estimates. |
| POST | `/api/ask` | Natural Language QA | Ingests `{"question": "..."}` (3 to 500 chars), verifies semantic cache, retrieves top-$k$, enforces relevance floor, prompts LLM, validates citations, and returns `AskResponse`. |

---

## 3. Quick Start: Clean Clone to Answered Question

### Step 1: Start Minikube with Calico CNI
Calico CNI is mandatory to enforce `NetworkPolicy` rules. The standard minikube network silently ignores policies.

```bash
minikube start --driver=docker --cni=calico --memory=6144 --cpus=4
minikube addons enable metrics-server
minikube addons enable ingress
```

### Step 2: Build Container Images and Load into Minikube
Build the multi-stage, non-root images locally and load them directly into minikube:

```bash
docker build -t rahbar-api:latest api/
docker build -t rahbar-indexer:latest indexer/
docker build -t rahbar-ui:latest ui/

minikube image load rahbar-api:latest
minikube image load rahbar-indexer:latest
minikube image load rahbar-ui:latest
```

### Step 3: Exact Kubernetes Apply Order

```bash
# 1. Create the dedicated namespace
kubectl apply -f k8s/base/namespace.yaml

# 2. Create the Secret from the command line (NEVER committed to git)
kubectl create secret generic rahbar-secret -n rahbar \
  --from-literal=LLM_API_KEY="${LLM_API_KEY:-placeholder_key}" \
  --dry-run=client -o yaml | kubectl apply -f -

# 3. Apply base configuration and service accounts
kubectl apply -f k8s/base/configmap.yaml
kubectl apply -f k8s/base/serviceaccounts.yaml

# 4. Deploy stateful data tiers (Chroma & Redis)
kubectl apply -f k8s/base/chroma-statefulset.yaml
kubectl apply -f k8s/base/redis.yaml

# 5. Deploy application serving tiers (API, UI, Ingress, HPA, NetworkPolicy)
kubectl apply -k k8s/overlays/prod

# 6. Wait for data tier rollout
kubectl rollout status statefulset/chroma -n rahbar --timeout=120s
kubectl rollout status deployment/redis -n rahbar --timeout=120s
```

---

## 4. Running the Indexer Job

Because the API only reads from Chroma, all API pods will report `0/1 READY` until the indexer runs and creates the collection. Run the indexer Job:

```bash
# Execute the indexer job manually from the CronJob template:
kubectl create job --from=cronjob/reindex manual-index-1 -n rahbar

# Watch the indexer complete:
kubectl get jobs -n rahbar -w
kubectl logs job/manual-index-1 -n rahbar
```

Once the Job completes with exit code 0, all 3 API pods pass their `/readyz` probes and transition to `1/1 READY`:

```bash
kubectl rollout status deployment/api -n rahbar
kubectl get pods -n rahbar
```

---

## 5. Querying the Service

Add `rahbar.local` to your `/etc/hosts` (pointing to `minikube ip` or `127.0.0.1` if running `minikube tunnel`).

```bash
# Ordinary grounded query:
curl -s -X POST "http://rahbar.local/api/ask" \
  -H "Content-Type: application/json" \
  -d '{"question": "What is the minimum attendance requirement for final examinations?"}' | jq .

# Must-abstain query (Hostel rules deliberately omitted):
curl -s -X POST "http://rahbar.local/api/ask" \
  -H "Content-Type: application/json" \
  -d '{"question": "What is the curfew time for student hostels at FAST-NUCES?"}' | jq .
```

---

## 7. RAGOps Commands (Parts A to F)

This section provides the exact CLI commands to execute and verify each RAGOps stage described in the reference paper (*Xu et al., 2026*).

### Part A: Data Management: Verify & Incremental Update
```bash
# 1. Run Verification stage (Quality, Completeness, Recency, Uniqueness) on Batch B
python indexer/pipeline/verify.py --corpus corpus/batch_b --quarantine corpus/quarantine

# 2. Run Incremental Update demonstration (0 chunks on unchanged corpus, selective replacement, orphan pruning, archival & rollback)
python scripts/demo_incremental.py
```

### Part B: Offline Testing Suite at Three Levels
```bash
# Run the complete 3-level evaluation suite twice with fixed seeds (seed=42) to evaluate stochasticity:
# Level 1: Module Level (embedding separation, latency, determinism)
# Level 2: Component Level (clean & noisy Recall@3/5, MRR, nDCG@5)
# Level 3: End-to-End Level (faithfulness, abstention, citation validity, p50/p95 latency, LLM-Judge calibration)
python eval/run_suite.py --golden eval/golden.jsonl --endpoint http://localhost:8000/api/ask
```

### Part C: Change Experiment & Release Gate
```bash
# Apply release gate against policy thresholds (exits 0 on PASS, 1 on FAIL):
# 1. Candidate A (Precision-optimized configuration: PASS)
python eval/gate.py --candidate eval/results/candidate_pass.json --config eval/gate_config.yaml

# 2. Candidate B (Flawed configuration: FAIL)
python eval/gate.py --candidate eval/results/candidate_fail.json --config eval/gate_config.yaml
```

### Part D: Observability, Traceability & Guardrails
```bash
# 1. Verify input & retrieval guardrails against prompt injection and Batch B poisoned chunks:
python scripts/test_guardrail.py

# 2. Inspect a specific trace record and reconstruct full prompt and evidence context:
python scripts/trace_inspect.py 4122a8cd0cf7422b81ce292225461222

# 3. Summarize trace logs and compute production KPIs (top-1 similarity distribution, abstention rate, cache hit rate, p95 latencies):
python scripts/trace_summary.py --file traces/traces.jsonl --output-dir eval/results
```

### Part E: Query Drift & Coverage Checking
```bash
# 1. Check semantic query coverage of live queries against Golden Set (flags gap if < 85%):
python eval/check_coverage.py --live eval/live_queries.jsonl --golden eval/golden.jsonl

# 2. Close the coverage gap by appending targeted test questions for uncovered topic clusters and verify coverage rises >= 85%:
python eval/close_gap.py --input-golden eval/golden.jsonl --expanded-golden eval/golden_expanded.jsonl --live eval/live_queries.jsonl
```

### Part F: Kubernetes Deployment & GitOps
```bash
# 1. Deploy Persistent Volume Claims for Data Lake and Results/Traces:
kubectl apply -f k8s/base/pvc.yaml

# 2. Deploy Release Gate Policy ConfigMap:
kubectl apply -f k8s/base/gate-configmap.yaml

# 3. Execute Document Ingestion Job:
kubectl apply -f k8s/base/ingest-job.yaml
kubectl wait --for=condition=complete job/rahbar-ingest-job -n rahbar --timeout=180s

# 4. Execute Offline Evaluation Job:
kubectl apply -f k8s/base/eval-job.yaml
kubectl wait --for=condition=complete job/rahbar-eval-job -n rahbar --timeout=300s

# 5. Demonstrate Rolling Update Rollback:
kubectl rollout undo deployment api -n rahbar
kubectl rollout status deployment api -n rahbar
```

---

## 8. Team & Authorship

- **Hanzala Ahsan** (`24i-3150` · `i243150@isb.nu.edu.pk`)
- **Sawaira Fareed** (`24i-3043` · `i243043@isb.nu.edu.pk`)

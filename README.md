# RAG-Based LMS Chatbot: Cybersecurity Knowledge Assistant

A Retrieval-Augmented Generation (RAG) chatbot for a Learning Management System that answers cybersecurity questions from an ingested corpus of PDF documents and **cites the sources it used**. It combines hybrid search (BM25 + dense embeddings), RAG Fusion, cross-encoder reranking, a Neo4j cybersecurity knowledge graph, and a self-evaluating LangGraph answer pipeline that retries or escalates to a human when it is not confident.

| | |
|---|---|
| **Course** | Generative AI (UCS748), Odd Semester 2026–27 |
| **Institute** | Thapar Institute of Engineering and Technology, Patiala |
| **Submitted to** | Abhishek Kataria |
| **Team** | Anjali Shrivastav (102495005), Jasjot Singh (102315098) |
| **Report** | [`docs/RAG_LMS_Chatbot_UCS748_Report.pdf`](docs/RAG_LMS_Chatbot_UCS748_Report.pdf) |
| **Slides** | [`docs/RAG_LMS_Chatbot_UCS748_Presentation.pptx`](docs/RAG_LMS_Chatbot_UCS748_Presentation.pptx) |

<p align="center">
  <img src="docs/images/chat.png" alt="Chat answer grounded in the uploaded cybersecurity PDFs, with sources and follow-up suggestions" width="720">
</p>

---

## Table of contents

1. [Features](#features)
2. [Architecture](#architecture)
3. [Tech stack](#tech-stack)
4. [Repository structure](#repository-structure)
5. [Setup and running (step by step)](#setup-and-running-step-by-step)
6. [Using the application](#using-the-application)
7. [Configuration reference](#configuration-reference)
8. [Testing and diagnostic scripts](#testing-and-diagnostic-scripts)
9. [Troubleshooting](#troubleshooting)
10. [Known limitations](#known-limitations)
11. [Acknowledgements](#acknowledgements)

---

## Features

**Document ingestion**
- PDF parsing with **PyPDFLoader + PyMuPDF**, with per-page text-quality checks. Scanned or broken pages are rendered at 300 DPI and passed through **EasyOCR**.
- **Adaptive chunking**: each document is profiled statistically and assigned one of six strategies (recursive, sentence, paragraph, sliding, structure, semantic). An LLM picks the strategy when the heuristic's confidence is below 0.75. Decisions are cached in Redis and PostgreSQL.
- **Embedded images** are extracted and OCR'd, then classified as text-dense or diagram-type. Diagrams get a caption from a vision-language model (pluggable: `mock`, `ollama`, `vllm`).
- **Incremental indexing** into ChromaDB through LangChain's `SQLRecordManager`. Re-ingesting an unchanged file does nothing.
- **Knowledge-graph extraction**: an LLM extracts cybersecurity entities and relationships (ThreatActor, Malware, Vulnerability, AttackTechnique, …) into Neo4j.
- Ingestion runs **asynchronously** via Kafka and a multi-process worker pool (`ingest_worker.py`).

**Retrieval and generation**
- **Hybrid retrieval**: BM25 and dense (`all-MiniLM-L6-v2`) search run in parallel and are merged with **Reciprocal Rank Fusion**.
- **RAG Fusion**: the LLM writes several rephrasings of the question, each is retrieved, and all result lists are fused.
- **Cross-encoder reranking** with FlashRank (`ms-marco-TinyBERT-L-2-v2`), with a per-source diversity cap.
- **Knowledge-graph augmentation**: related entities from Neo4j are added to the prompt.
- **LangGraph state machine**: classify → recall memory → cache check → retrieve → generate → **self-evaluate (score 1–5)** → retry with a reformulated question, escalate to a human, or fall back to general knowledge.
- **Multi-part question decomposition**: a compound question becomes a choice of sub-questions.
- **Follow-up suggestions** after every answer.

**Platform**
- **Three-tier response cache**: Redis exact match → semantic (embedding similarity) cache → full pipeline.
- **Persistent cross-session memory** per user (mem0 + pgvector), consolidated with a token-batched sliding window.
- **Token-based rate limiting** (50,000 tokens per user per 4 hours) and per-user request locking.
- **Human-in-the-loop feedback**: an admin's thumbs-down plus a corrected answer is written into the vector store and cache.
- **Low-confidence escalation**: the user is offered email escalation, and the admin answers through a single-use token link.
- **Admin dashboard** (Chart.js): query log, average score, cache-hit rate, and score distribution.
- **Admin document management**: upload, list, view, and soft-delete (archived chunks are filtered at query time).
- Voice input and text-to-speech (Web Speech API), multilingual translation, and role-based access control.

<p align="center">
  <img src="docs/images/dashboard.png" alt="RAG evaluation dashboard" width="49%">
  <img src="docs/images/feedback.png" alt="Admin human-in-the-loop correction dialog" width="49%">
</p>

---

## Architecture

The system runs as **three Python processes** connected through five infrastructure services:

| Process | Role |
|---|---|
| `app.py` | Flask web app. Serves the UI, handles login, uploads and admin routes, answers cache hits directly, and pushes cache misses to Kafka. |
| `worker.py` | Chat worker. Consumes `chat-requests` from Kafka, runs the RAG / LangGraph pipeline, and writes results to Redis (the UI polls for them). |
| `ingest_worker.py` | Ingestion worker. Consumes `document-ingestion` jobs from Kafka and processes PDFs in a pool of OS processes. |

| Service | Used for |
|---|---|
| PostgreSQL (+ pgvector) | Users, chat history, processed files, chunking decisions, semantic cache, evaluations, feedback, escalations, mem0 memories |
| Redis | Exact-match cache, rate limits, request locks, deleted-file blacklist, results hand-off, vector-store reload pub/sub |
| Apache Kafka (KRaft) | Async queues: `chat-requests`, `document-ingestion` |
| ChromaDB | Vector store of document chunks + metadata |
| Neo4j | Cybersecurity knowledge graph |

```mermaid
flowchart LR
    U[User browser] -->|/chat| A[app.py<br/>Flask]
    A -->|1. exact match| R[(Redis)]
    A -->|2. semantic cache| P[(PostgreSQL)]
    A -->|3. miss: enqueue| K{{Kafka<br/>chat-requests}}
    K --> W[worker.py<br/>LangGraph pipeline]
    W -->|BM25 + dense| C[(ChromaDB)]
    W -->|entities| N[(Neo4j)]
    W -->|LLM calls| G[Groq<br/>Llama 3.3 70B]
    W -->|result| R
    U -.->|poll /chat/result| A
    U -->|upload PDF| A -->|enqueue| K2{{Kafka<br/>document-ingestion}}
    K2 --> I[ingest_worker.py<br/>process pool]
    I --> C
    I --> N
    I -->|reload signal| R
```

<details>
<summary><b>Full architecture & workflow diagram (from the report)</b></summary>
<p align="center"><img src="docs/images/architecture.png" alt="Full architecture and workflow" width="800"></p>
</details>

**LangGraph answer pipeline** (`graph_answer.py`, enabled with `USE_LANGGRAPH=true`):

```mermaid
flowchart TD
    S([question]) --> CL[classify] --> RM[recall_memory]
    RM -->|casual / list-documents| GEN[generate]
    RM -->|document question| CC[cache_check]
    CC -->|hit| FIN[finalize]
    CC -->|miss| RET[retrieve<br/>RAG Fusion + RRF + rerank + graph]
    RET --> GEN --> EV[evaluate<br/>score 1-5]
    EV -->|score > 3| FIN
    EV -->|score 3, first try| RT[retry<br/>reformulate] --> RET
    EV -->|score ≤ 2| ESC[escalate_flag] --> FIN
    EV -->|no info in docs| GK[general_knowledge] --> FIN
    FIN --> SM[save_memory] --> E([answer])
```

---

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, Flask 3.1, Flask-SQLAlchemy, Flask-WTF (CSRF), Flask-Mail, APScheduler |
| LLM | Groq API: `llama-3.3-70b-versatile` (answers, evaluation, graph extraction), `llama-3.1-8b-instant` (chunking advice) |
| Orchestration | LangChain 1.x, LangGraph |
| Embeddings | `all-MiniLM-L6-v2` (Sentence-Transformers, 384-dim) |
| Retrieval | ChromaDB (dense), BM25 (`rank-bm25`), Reciprocal Rank Fusion, RAG Fusion |
| Reranking | FlashRank `ms-marco-TinyBERT-L-2-v2` |
| Knowledge graph | Neo4j 5 |
| Memory | mem0 (pgvector backend) |
| Messaging / caching | Apache Kafka (KRaft), Redis |
| Database | PostgreSQL 16 + pgvector |
| Document processing | PyMuPDF, PyPDF, pdf2image + Poppler, EasyOCR, VLM captioning (Ollama / vLLM / mock) |
| Frontend | HTML, CSS, vanilla JS, Bootstrap 5, marked.js, Chart.js, Web Speech API |

---

## Repository structure

```
rag-lms-chatbot/
├── app.py                  # Flask web app (entry point #1)
├── worker.py               # Kafka chat worker: runs the answer pipeline (entry point #2)
├── ingest_worker.py        # Kafka ingestion worker with process pool (entry point #3)
├── ingest.py               # PDF parsing, OCR, adaptive chunking, ChromaDB sync, graph build
├── graph_answer.py         # LangGraph state machine (classify → … → finalize)
├── graph_handler.py        # Neo4j knowledge-graph extraction & retrieval
├── graph_tools.py          # LangChain tools wrapping retrieval / graph / cache / escalation
├── vision_handler.py       # Image classification + VLM captioning backends
├── ocr_handler.py          # EasyOCR wrapper
├── kafka_handler.py        # Kafka producers/consumers and topic names
├── extensions.py           # Shared singletons: DB, Redis, embeddings, LLMs, reranker
├── config.py               # App configuration (rate limits, cache TTLs, RRF k, …)
├── logging_config.py       # Structured JSON logging with request/trace IDs
├── redis_helpers.py        # Redis source-index helpers
├── models/models.py        # SQLAlchemy models (users, chat history, files, cache, feedback, …)
├── routes/                 # Flask blueprints: auth, chat, admin, escalation
├── services/               # rag.py (retrieval + generation), cache, vectorstore, memory,
│                           #   evaluation (LLM-as-judge), intent classifier
├── templates/ static/      # Chat UI, admin dashboard, document manager
├── sample_documents/       # Sample cybersecurity PDFs to ingest for a quick demo
├── scripts/                # Setup, maintenance and diagnostic scripts (run with python -m)
├── tests/                  # Manual end-to-end test scripts for each pipeline stage
├── docs/                   # Project report (PDF), presentation (PPTX), images
├── docker-compose.yml      # PostgreSQL+pgvector, Redis, Kafka, Neo4j
├── docker/postgres-init.sql
├── start_all.ps1           # Windows: start the 3 app processes in separate terminals
├── start_all.sh            # Linux/macOS equivalent
├── requirements.txt        # Pinned direct dependencies
├── requirements-lock.txt   # Full pinned environment (all transitive deps)
└── .env.example            # Template for your .env
```

---

## Setup and running (step by step)

These steps were written for **Windows 10/11 (PowerShell)**, the original development platform. Linux/macOS equivalents are given where they differ.

### 0. Prerequisites

| Tool | Version | Notes |
|---|---|---|
| [Python](https://www.python.org/downloads/) | **3.12.x** | The pinned packages target 3.12 |
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) | any recent | Runs PostgreSQL, Redis, Kafka and Neo4j. See [running without Docker](#running-without-docker) if you can't use it |
| [Git](https://git-scm.com/) | any | |
| [Poppler](https://github.com/oschwartz10612/poppler-windows/releases) | any | *Optional*, only needed for OCR of scanned PDF pages. Linux: `sudo apt install poppler-utils`, macOS: `brew install poppler` |
| Groq API key | free | Create one at <https://console.groq.com/keys> |

You need roughly **4 GB of disk space** (PyTorch, models, Docker images) and an internet connection on the first run, when the embedding, reranker and OCR models download.

### 1. Clone the repository

```powershell
git clone https://github.com/jasjot06/rag-lms-chatbot.git
cd rag-lms-chatbot
```

### 2. Create a virtual environment and install dependencies

The scripts expect the venv folder to be called `venv`.

```powershell
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

```bash
# Linux / macOS
python3.12 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

> For an exact copy of the original environment, use `pip install -r requirements-lock.txt` instead.
> If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

### 3. Configure environment variables

```powershell
Copy-Item .env.example .env      # Linux/macOS: cp .env.example .env
```

Open `.env` and set at least **`GROQ_API_KEY`** and **`SECRET_KEY`**. Every other default already matches `docker-compose.yml`. On Windows, also set `POPPLER_PATH` if Poppler's `bin` folder is not on your `PATH`.

### 4. Start the infrastructure

```powershell
docker compose up -d     # PostgreSQL+pgvector :5432, Redis :6379, Kafka :9092, Neo4j :7474/:7687
docker compose ps        # wait until postgres and redis show "healthy"
```

Then start **ChromaDB** from the venv, in its own terminal, and leave it running:

```powershell
.\venv\Scripts\Activate.ps1
chroma run --path chroma_data --port 8000
```

### 5. Start the application

**Windows:** one command opens three terminals (`app.py`, `worker.py`, `ingest_worker.py`):

```powershell
.\start_all.ps1
```

**Linux/macOS:**

```bash
./start_all.sh        # logs go to logs/*.console.log; stop with: kill $(cat .pids)
```

Or start them manually, each in its own terminal with the venv active and in this order: `python app.py`, then `python worker.py`, then `python ingest_worker.py`.

The first start of `app.py` **creates all database tables** and downloads the models, which can take a few minutes. It's ready when the terminal shows `Running on http://127.0.0.1:5000`.

### 6. Create an account and make it admin

1. Open <http://127.0.0.1:5000> and **sign up**.
2. Promote that user to admin (in a new terminal with the venv active):

   ```powershell
   python -m scripts.create_admin <your-username>
   ```

3. Log out and log back in. The **Docs / Dashboard / All Docs** buttons now appear.

### 7. Load the sample cybersecurity documents

Pick **either** option:

- **A. Through the UI:** click the **📎** button next to the message box (admins only) and upload PDFs from `sample_documents/`. The ingestion worker processes them in the background.
- **B. In bulk from the command line:**

  ```powershell
  python -m scripts.rebuild_everything --from sample_documents
  ```

  This copies the PDFs into `documents/`, chunks and embeds them into ChromaDB, builds the Neo4j knowledge graph, and signals the running chat worker to reload.

### 8. Ask questions

Try, for example:

- *What is ransomware and how does it spread?*
- *Explain zero trust security.*
- *What is Cybersecurity Mesh Architecture?*
- *What are zero-day vulnerabilities and how are they mitigated?*
- *What is phishing? How do I prevent it?* (a multi-part question, which triggers decomposition)

Every answer lists its **source PDFs**. The dashboard (<http://127.0.0.1:5000/admin-dashboard>) shows evaluation scores and cache hits. Asking the same question again returns instantly from the **Redis** cache, and a re-phrased one from the **semantic** cache.

### 9. Stop everything

Close the three app terminals (or `kill $(cat .pids)`) and the Chroma terminal, then:

```powershell
docker compose down        # keeps data; add -v to wipe all databases
```

### Running without Docker

Install and start these natively instead, using the same ports and credentials as `.env`:

- **PostgreSQL 16** with the **pgvector** extension. Create a database called `mem0_db` and run `CREATE EXTENSION vector;` in both `postgres` and `mem0_db` (see `docker/postgres-init.sql`).
- **Redis** on 6379. On Windows use [Memurai](https://www.memurai.com/) or Redis inside WSL.
- **Apache Kafka 4.x in KRaft mode** (needs Java 17+):

  ```powershell
  cd C:\kafka_2.13-4.3.0
  $id = .\bin\windows\kafka-storage.bat random-uuid
  .\bin\windows\kafka-storage.bat format --standalone -t $id -c .\config\server.properties
  .\bin\windows\kafka-server-start.bat .\config\server.properties
  ```

- **Neo4j 5** (Neo4j Desktop or server) on bolt port 7687, with the password set in `NEO4J_PASSWORD`.

---

## Using the application

| Role | What you can do |
|---|---|
| **User** | Chat, see sources, pick follow-up questions, use voice input / read-aloud, translate answers, give thumbs-up / thumbs-down, escalate low-confidence answers by email |
| **Admin** | Everything above, plus upload / view / soft-delete documents, correct wrong answers (written to the knowledge base), view the analytics dashboard, and resolve escalations |

Main HTTP endpoints:

| Endpoint | Description |
|---|---|
| `GET /` | Chat UI (login / sign-up) |
| `POST /signup`, `POST /login`, `POST /logout` | Authentication |
| `POST /chat` · `GET /chat/result/<id>` | Ask a question · poll for the queued answer |
| `GET /rate-limit/status` | Tokens used / remaining |
| `POST /upload` · `GET /upload/result/<id>` | Upload a PDF (admin) · poll ingestion status |
| `GET /documents` · `DELETE /documents/<name>` | List / soft-delete documents |
| `GET /admin-dashboard` · `GET /dashboard` | Dashboard page · dashboard data (JSON) |
| `POST /admin/feedback` | Submit a corrected answer |
| `POST /escalate` · `/admin/resolve/<token>` | Escalate to admin · admin answers via emailed link |

---

## Configuration reference

All configuration is read from `.env` (see [`.env.example`](.env.example) for the full annotated list).

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | *(required)* | LLM access |
| `SECRET_KEY` | `dev-secret-change-me` | Flask session signing |
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/postgres` | Main database |
| `MEM0_PG_*` | `postgres` / `postgres` @ `localhost:5432/mem0_db` | mem0 memory store |
| `NEO4J_URI` / `NEO4J_USERNAME` / `NEO4J_PASSWORD` | `bolt://localhost:7687` / `neo4j` / `password123` | Knowledge graph |
| `REDIS_HOST` / `REDIS_PORT` | `localhost` / `6379` | Redis |
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` | Kafka |
| `CHROMA_HOST` / `CHROMA_PORT` | `localhost` / `8000` | ChromaDB server |
| `USE_LANGGRAPH` | `false` in code, `true` in `.env.example` | LangGraph pipeline vs. legacy linear pipeline |
| `MAX_INGEST_WORKERS` | `4` in code, `2` in `.env.example` | Parallel ingestion processes |
| `VLM_BACKEND` | `mock` | Diagram captioning: `mock`, `ollama`, or `vllm` |
| `POPPLER_PATH` | *(empty → use PATH)* | Poppler `bin` folder for scanned-page OCR |
| `SENDER_EMAIL` / `GMAIL_APP_PASSWORD` / `ADMIN_EMAIL` | *(empty)* | Optional email escalation |

Tunable constants in `config.py`: `TOKEN_LIMIT_MAX` (50,000), `RATE_LIMIT_WINDOW` (4 h), `RRF_K` (60), and cache TTLs per content type.

---

## Testing and diagnostic scripts

Run every script **from the project root** with the venv active, using `python -m`, and with the infrastructure and a populated vector store running.

**End-to-end checks (`tests/`):**

| Command | Checks |
|---|---|
| `python -m tests.test_reranker` | FlashRank loads and ranks correctly (no services needed) |
| `python -m tests.test_intent` | Embedding-based intent classifier on sample queries |
| `python -m tests.test_rerank` | Hybrid retrieval + reranking for a sample question |
| `python -m tests.test_rag_fusion` | Query variations, RAG Fusion vs. single-query retrieval |
| `python -m tests.test_graph` | Full LangGraph pipeline on a sample question |

**Maintenance and diagnostics (`scripts/`):**

| Command | Purpose |
|---|---|
| `python -m scripts.create_admin <user>` | Promote a user to admin |
| `python -m scripts.rebuild_everything [--from DIR]` | Bulk (re)ingest PDFs |
| `python -m scripts.query_test "question"` | Show which chunks ChromaDB returns for a query |
| `python -m scripts.debug_retrieval "question"` | Print every retrieval / rerank stage with scores |
| `python -m scripts.verify_image_ingestion [file.pdf]` | Confirm image OCR / caption metadata landed in ChromaDB |
| `python -m scripts.inspect_filetypes` | List indexed sources by file type |
| `python -m scripts.check_blacklist` | Inspect the soft-delete blacklist vs. ChromaDB |
| `python -m scripts.check_pgvector` | Verify the pgvector extension |
| `python -m scripts.check_user_memories <user_id>` | View / delete a user's mem0 memories |
| `python -m scripts.clear_poisoned_cache [--execute]` | Remove bad cached answers (dry-run by default) |
| `python -m scripts.migrate` / `scripts.add_ip_columns` | Schema helpers for databases created by older versions |

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Connection refused` on port 8000 at startup | ChromaDB isn't running: `chroma run --path chroma_data --port 8000` |
| Chat stays on "⏳ Processing your request…" | `worker.py` isn't running, or Kafka is down (`docker compose ps`) |
| Upload stays "queued" | `ingest_worker.py` isn't running |
| `KafkaTimeoutError` / `NoBrokersAvailable` | Kafka is still starting. Wait about 15 s after `docker compose up -d` and restart the app processes |
| `psycopg2.OperationalError … mem0_db does not exist` | The Postgres volume was created before the init script ran. Use `docker compose down -v` then `up -d`, or create `mem0_db` manually |
| Neo4j authentication error | `NEO4J_PASSWORD` in `.env` must match `NEO4J_AUTH` in `docker-compose.yml` |
| `Unable to get page count. Is poppler installed?` | Install Poppler and set `POPPLER_PATH` (only affects scanned pages) |
| Groq `429 rate_limit_exceeded` | Free-tier limit. The app retries automatically, so wait a minute |
| Answers ignore newly uploaded files | The worker reloads on a Redis signal after ingestion. If you ingested while `worker.py` was stopped, restart it |
| Models fail to download | Set `HF_HUB_OFFLINE=0` in `.env` and check your internet connection |

---

## Known limitations

- Diagram captioning defaults to a **mock** VLM backend. Real captions need a GPU-hosted model (Qwen3-VL-30B-A3B-Instruct recommended) via `VLM_BACKEND=vllm`.
- Only **PDF** uploads are supported.
- Soft-deleted documents have no "restore" button yet.
- Document state is tracked in three stores (ChromaDB, the SQLite record manager, PostgreSQL). See Section 12 of the report for the desync issues found and fixed.

See Section 15 of the [report](docs/RAG_LMS_Chatbot_UCS748_Report.pdf) for future work.

---

## Acknowledgements

- **Abhishek Kataria**, faculty for Generative AI (UCS748), for guidance and feedback.
- Sample corpus: *Cyber Security Digital Notes (R18A0521)*, Malla Reddy College of Engineering & Technology, plus short cybersecurity articles. They are included only as demo data for the retrieval system.
- Open-source projects: LangChain, LangGraph, ChromaDB, FlashRank, Sentence-Transformers, mem0, EasyOCR, Neo4j, Apache Kafka, Redis, and PostgreSQL / pgvector.

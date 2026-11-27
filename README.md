<h1 align="center">📘 Company Handbook Q&A — a RAG System</h1>

Ask a question in plain English and get an answer taken **only** from the public employee handbooks of five companies: **Basecamp, GitLab, Niteo, PostHog and Sourcegraph**. Built in Python with LangChain, a local Chroma vector database, local embeddings via Ollama, and Groq for the answers.

> Ask *"How is profit split at Niteo?"* and it finds the right handbook section, answers from it, and tells you which company the answer came from. If the handbooks don't cover it, it says so instead of guessing.

---

## 📚 How it works

RAG happens in two phases. **Phase 1 runs once** (building the database); **Phase 2 runs on every question**.

```mermaid
flowchart LR
    subgraph P1["📥 Phase 1 · Indexing — runs once"]
        direction TB
        A["📄 80 handbook files<br>(75 Markdown + 5 PDF)"] --> B["1 · Tag each file<br>company + topic from the file name"]
        B --> C["2 · Split into chunks<br>by headings, then 1000 chars / 200 overlap"]
        C --> D["3 · Embed each chunk<br>Ollama nomic-embed-text"]
        D --> E["4 · Store in Chroma<br>Chroma-DB/ (2,581 chunks)"]
    end
    subgraph P2["🔎 Phase 2 · Answering — runs on every question"]
        direction TB
        Q["❓ User question"] --> R["1 · Detect the company<br>filter the search to its chunks"]
        R --> S["2 · Rewrite the question<br>into a short search phrase"]
        S --> T["3 · Retrieve the best chunks<br>similarity · MMR · hybrid + reranker"]
        T --> U["4 · Groq LLM writes the answer<br>using only those chunks"]
    end
    P1 -. "same embedding model · same Chroma database" .-> P2
```

| Phase | Step | What happens |
|---|---|---|
| `INDEX` | 1 · Tag | `gitlab_hiring.md` → `company = gitlab`, `topic = hiring`, saved as metadata on every chunk |
| `INDEX` | 2 · Chunk | Markdown files are cut at `#` and `##` headings first; anything still longer than **1000 characters** is split again with a **200-character** overlap |
| `INDEX` | 3 · Embed | Each chunk → a vector via Ollama `nomic-embed-text` (runs locally, no key needed) |
| `INDEX` | 4 · Store | Vectors, text and metadata go into Chroma under `Chroma-DB/` |
| `ANSWER` | 1 · Filter | If the question names a company, only that company's chunks are searched. Name two companies and each one gets its own search |
| `ANSWER` | 2 · Rewrite | The LLM turns the question into a clean search phrase (fixes typos, drops words like "compare" or "list") |
| `ANSWER` | 3 · Retrieve | The best chunks are fetched — how depends on the version (see below) |
| `ANSWER` | 4 · Answer | Groq `openai/gpt-oss-120b` answers from those chunks only, and names the company |

---

## 🔀 Three retrieval versions

The same pipeline with three different searches, so they can be compared fairly.

| File | Search | In short |
|---|---|---|
| `main_0.py` | Similarity search | The 6 chunks closest in meaning |
| `main_1.py` | MMR | Close in meaning **and** different from each other |
| `main_2.py` | Hybrid + reranker | Dense search + BM25 keyword search, merged, then re-scored by the cross-encoder `BAAI/bge-reranker-v2-m3` |

`main.py` is the main chat (MMR, with more chunks per answer) and `app.py` is the web app.

### 📊 Results

Scored with **RAGAS** on 25 questions (`eval_questions.json`), with Gemini as the judge. Scores go from 0 to 1; higher is better.

| Version | Context Precision | Context Recall | Faithfulness | Hit rate |
|---|---|---|---|---|
| `main_0` · similarity | 0.626 | 0.887 | 0.929 | 25 / 25 |
| `main_1` · MMR | 0.648 | 0.793 | 0.916 | 25 / 25 |
| `main_2` · hybrid + reranker | **0.729** | **0.893** | **0.980** | 25 / 25 |

Latency for one full answer, measured with **LangSmith** on 40 questions (`latency_questions.json`):

| Version | P50 | Average | P95 |
|---|---|---|---|
| `main_0` · similarity | 1.83 s | 1.94 s | 2.65 s |
| `main_1` · MMR | 1.87 s | 1.96 s | 2.81 s |
| `main_2` · hybrid + reranker | 5.29 s | 5.60 s | 8.47 s |

**Takeaway:** hybrid search with reranking gives the best answers on every quality score, but takes roughly three times as long per question.

<sub>One stalled `main_1` run (over 30 minutes) is left out of its latency row. Full per-question reports are in `evaluation_results/`, raw timings in `latency_results/`.</sub>

---

## 🚀 Setup — step by step

Follow the steps **in order**. Each step says how to check it worked.

**Before you start, you need:**

| Tool | What it's for | Install |
|---|---|---|
| Python 3.12 | runs everything | `brew install python@3.12` (or python.org) |
| [Ollama](https://ollama.com) | local embedding model (free, no key) | `brew install ollama` |
| Groq API key | the LLM that writes the answers | free tier at [console.groq.com](https://console.groq.com) |
| Gemini API key *(optional)* | only for the RAGAS evaluation | free tier at [aistudio.google.com](https://aistudio.google.com) |
| LangSmith API key *(optional)* | only for the latency measurement | free tier at [smith.langchain.com](https://smith.langchain.com) |

### ![STEP 1](https://img.shields.io/badge/STEP%201-DOWNLOAD%20THE%20PROJECT-2563eb?style=for-the-badge&labelColor=000000)

```bash
git clone <your-repo-url>
cd <your-repo-folder>
```

No git? Download the project as a ZIP, unzip it, and `cd` into the folder.

### ![STEP 2](https://img.shields.io/badge/STEP%202-INSTALL%20DEPENDENCIES-7c3aed?style=for-the-badge&labelColor=000000)

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

✅ *Check:* `python -c "import chromadb, langchain; print('ok')"` prints `ok`.

### ![STEP 3](https://img.shields.io/badge/STEP%203-OLLAMA%20%2B%20EMBED%20MODEL-ea580c?style=for-the-badge&labelColor=000000)

```bash
ollama serve &                  # skip if Ollama is already running
ollama pull nomic-embed-text    # embedding model (~270 MB)
```

✅ *Check:* `ollama list` shows `nomic-embed-text`.

### ![STEP 4](https://img.shields.io/badge/STEP%204-ADD%20YOUR%20API%20KEYS-db2777?style=for-the-badge&labelColor=000000)

Create a file named `.env` in the project folder:

```bash
GROQ_API_KEY=your_groq_key
GEMINI_API_KEY=your_gemini_key          # optional, for evaluate_*.py
LANGSMITH_API_KEY=your_langsmith_key    # optional, for latency_langsmith.py
```

Never commit this file — keep `.env` in your `.gitignore`.

### ![STEP 5](https://img.shields.io/badge/STEP%205-BUILD%20THE%20DATABASE-16a34a?style=for-the-badge&labelColor=000000)

```bash
python create_database.py
```

This loads every `.md`, `.pdf` and `.txt` file in `document loaders/`, chunks and embeds them, and saves the result in `Chroma-DB/`. It takes a few minutes.

✅ *Check:* it prints `Created ... chunks` and a `Chroma-DB/` folder appears.

> Run this **once**. Running it again adds the same chunks a second time — delete `Chroma-DB/` first if you want to rebuild.

### ![STEP 6](https://img.shields.io/badge/STEP%206-ASK%20YOUR%20FIRST%20QUESTION-0d9488?style=for-the-badge&labelColor=000000)

**In the terminal:**

```bash
python main.py        # or main_0.py / main_1.py / main_2.py
```

```
You : How many weeks of paid parental leave does Sourcegraph offer?
You : Compare the hiring process at GitLab and Niteo
You : 0                ← exits
```

**In the browser:**

```bash
streamlit run app.py
```

✅ *Check:* the answer names the company it came from.

`main_2.py` downloads the reranker model (about 2 GB) the first time it runs, so its first start is slow.

### ![STEP 7](https://img.shields.io/badge/STEP%207-EVALUATE%20(OPTIONAL)-64748b?style=for-the-badge&labelColor=000000)

```bash
python evaluate_2.py           # all 25 questions for main_2 (also evaluate_0.py, evaluate_1.py)
python evaluate_2.py 2         # quick test: first 2 questions only
python latency_langsmith.py 2  # latency of main_2 on 40 questions (0, 1 or 2)
```

Scores are saved to `evaluation_results/` and timings to `latency_results/`.

### ![Troubleshooting](https://img.shields.io/badge/FIXES-TROUBLESHOOTING-dc2626?style=for-the-badge&labelColor=000000)

| Symptom | Cause | Fix |
|---|---|---|
| `connection refused` when embedding | Ollama is not running | `ollama serve` |
| `model "nomic-embed-text" not found` | model not pulled | `ollama pull nomic-embed-text` |
| Groq authentication error | missing or wrong key | check `GROQ_API_KEY` in `.env` |
| `Companies in database: []` | database not built yet | run `python create_database.py` |
| The same chunk shows up twice in the sources | database was built twice | delete `Chroma-DB/` and redo Step 5 |
| Groq rate-limit error (429) | free-tier limit reached | wait a minute and ask again |

---

## 📂 Project Layout

```
├── README.md                  ← you are here
├── requirements.txt           Python packages
├── .env                       your API keys (create it yourself, never commit)
│
├── create_database.py         📥 builds the Chroma database (run once)
├── main.py                    💬 main terminal chat (MMR search)
├── main_0.py                  version 0 · similarity search
├── main_1.py                  version 1 · MMR search
├── main_2.py                  version 2 · hybrid search + reranker
├── app.py                     🌐 Streamlit web app
│
├── evaluate_0.py / _1 / _2    📊 RAGAS evaluation of each version
├── eval_questions.json        25 questions with reference answers
├── latency_langsmith.py       ⏱ latency measurement with LangSmith
├── latency_questions.json     40 questions for the latency run
│
├── document loaders/          📚 THE CORPUS — 80 handbook files, 5 companies
│                              (basecamp_*, gitlab_*, niteo_*, posthog_*, sourcegraph_*)
├── Chroma-DB/                 the vector database (built by create_database.py)
├── evaluation_results/        evaluation reports (E_0.md, E_1.md, E_2.md)
└── latency_results/           latency timings (latency_results_0/1/2.json)
```

**Stack:** Python · LangChain · Chroma · Ollama (`nomic-embed-text`) · Groq (`openai/gpt-oss-120b`) · BM25 · `bge-reranker-v2-m3` · RAGAS · LangSmith · Streamlit

# Latency measurement with LangSmith
#
# Runs the questions in latency_questions.json through one version of the pipeline
# with LangSmith tracing on, then reads the latency back from LangSmith.
#
#   python latency_langsmith.py 0     -> same search as main_0.py (similarity)
#   python latency_langsmith.py 1     -> same search as main_1.py (MMR)
#   python latency_langsmith.py 2     -> same search as main_2.py (dense + BM25 + reranker)
#
# Each version is traced into its own LangSmith project: rag-main_0, rag-main_1, rag-main_2.
# Only answers are produced here (no RAGAS scoring).

import os
import re
import sys
import json
import time
import statistics
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()

VERSION = sys.argv[1] if len(sys.argv) > 1 else "0"
PROJECT = f"rag-main_{VERSION}"

# Turn LangSmith tracing on (must be set before the pipeline runs)
os.environ["LANGSMITH_TRACING"] = "true"
os.environ["LANGSMITH_PROJECT"] = PROJECT

from langsmith import Client, traceable
from langchain_core.tracers.langchain import wait_for_all_tracers
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.documents import Document

PAUSE = 20   # seconds between questions (Groq free tier allows 8000 tokens per minute)


# ---------- Same setup as the main files ----------

embedding_model = OllamaEmbeddings(model="nomic-embed-text")

vectorstore = Chroma(
    persist_directory= "Chroma-DB",
    embedding_function=embedding_model
)

stored = vectorstore.get(include=["documents", "metadatas"])
all_chunks = [
    Document(page_content=text, metadata=metadata)
    for text, metadata in zip(stored["documents"], stored["metadatas"])
]
COMPANIES = sorted({chunk.metadata["company"] for chunk in all_chunks if chunk.metadata.get("company")})

llm = ChatGroq(model = "openai/gpt-oss-120b", temperature=0, max_retries=6)

prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """You are a helpful AI assistant.

               Use ONLY the provided context to answer the question.

               Always say which company the answer comes from.

               If the answer is not present in the context,
               say: "I could not find the answer in the document."
            """
        ),
        (
            "human",
            """Context:
            {context}

            Question:
            {question}
            """
        )
    ]
)

rewrite_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """Turn the user's question into a short search phrase.
               Fix spelling mistakes.
               Remove company names, greetings, and instructions like compare, list or summarize.
               Reply with only the search phrase.
            """
        ),
        (
            "human",
            "{question}"
        )
    ]
)


# ---------- The three searches ----------

def search_similarity(question, search_query, company, keep):
    """main_0.py: default similarity search."""
    kwargs = {"k": keep, "filter": {"company": company}} if company else {"k": keep}
    return vectorstore.as_retriever(search_kwargs = kwargs).invoke(search_query)


def search_mmr(question, search_query, company, keep):
    """main_1.py: MMR when a company is named, default similarity search otherwise."""
    if company:
        retriever = vectorstore.as_retriever(
            search_type = "mmr",
            search_kwargs = {"k": keep, "fetch_k": 20, "lambda_mult": 0.6, "filter": {"company": company}}
        )
    else:
        retriever = vectorstore.as_retriever(search_kwargs = {"k": 6})
    return retriever.invoke(search_query)


if VERSION == "2":
    from rank_bm25 import BM25Okapi                  # BM25 sparse retrieval
    from sentence_transformers import CrossEncoder   # cross-encoder reranker

    CANDIDATES = 10   # chunks taken from each search before reranking

    def tokenize(text):
        return re.findall(r"\w+", text.lower())

    bm25_indexes = {}
    for company in [None] + COMPANIES:
        chunks = [c for c in all_chunks if company is None or c.metadata.get("company") == company]
        bm25_indexes[company] = (chunks, BM25Okapi([tokenize(c.page_content) for c in chunks]))

    reranker = CrossEncoder("BAAI/bge-reranker-v2-m3")


@traceable(name="hybrid_search_and_rerank", run_type="retriever")
def search_hybrid(question, search_query, company, keep):
    """main_2.py: dense search + BM25, merged, then reranked by the cross-encoder."""
    dense = vectorstore.similarity_search(
        search_query,
        k=CANDIDATES,
        filter={"company": company} if company else None
    )
    chunks, bm25 = bm25_indexes[company]
    sparse = bm25.get_top_n(tokenize(search_query), chunks, n=CANDIDATES)
    candidates = list({doc.page_content: doc for doc in dense + sparse}.values())
    scores = reranker.predict([(question, doc.page_content) for doc in candidates])
    ranked = sorted(zip(scores, candidates), key=lambda pair: pair[0], reverse=True)
    return [doc for _, doc in ranked[:keep]]


SEARCH = {"0": search_similarity, "1": search_mmr, "2": search_hybrid}[VERSION]


# ---------- One full question (this is what LangSmith times) ----------

@traceable(name="rag_question", run_type="chain")
def ask(query):
    companies = [c for c in COMPANIES if c in query.lower()]

    search_query = llm.invoke(rewrite_prompt.invoke({"question": query})).content.strip()

    keep = 6 if len(companies) <= 1 else 4   # 4 chunks each when comparing companies

    docs = []
    for company in (companies or [None]):
        docs.extend(SEARCH(query, search_query, company, keep))

    context = "\n\n".join(
        f"[Company: {doc.metadata.get('company')} | Topic: {doc.metadata.get('topic')} | Section: {doc.metadata.get('section', '-')}]\n{doc.page_content}"
        for doc in docs
    )

    return llm.invoke(prompt.invoke({"context": context, "question": query})).content


# ---------- Run the questions ----------

with open("latency_questions.json", encoding="utf-8") as f:
    questions = json.load(f)

if len(sys.argv) > 2:
    questions = questions[:int(sys.argv[2])]

# Warm up the local models once, so the first question is not slowed by model loading
embedding_model.embed_query("warm up")
if VERSION == "2":
    reranker.predict([("warm up", "warm up")])

batch_start = datetime.now(timezone.utc)
local_seconds = []

for number, question in enumerate(questions, start=1):
    start = time.time()
    answer = ask(question)
    seconds = time.time() - start
    local_seconds.append(seconds)
    print(f"[{number}/{len(questions)}] {seconds:.1f}s | {question}")
    if number < len(questions):
        time.sleep(PAUSE)

wait_for_all_tracers()
time.sleep(15)   # give LangSmith a moment to store the last traces


# ---------- Read the latency back from LangSmith ----------

client = Client()
runs = [
    run for run in client.list_runs(project_name=PROJECT, is_root=True, start_time=batch_start)
    if run.name == "rag_question" and run.end_time is not None
]
latencies = sorted((run.end_time - run.start_time).total_seconds() for run in runs)

def percentile(values, p):
    index = min(len(values) - 1, max(0, round(p / 100 * (len(values) - 1))))
    return values[index]

print(f"\n===== LangSmith latency: {PROJECT} =====")
print(f"Traced runs      : {len(latencies)} of {len(questions)} questions")
if latencies:
    print(f"Latency P50      : {statistics.median(latencies):.2f}s")
    print(f"Latency average  : {statistics.mean(latencies):.2f}s")
    print(f"Latency P95      : {percentile(latencies, 95):.2f}s")
    print(f"Latency P99      : {percentile(latencies, 99):.2f}s")
    print(f"Fastest / slowest: {latencies[0]:.2f}s / {latencies[-1]:.2f}s")
print(f"(Local timing check: P50 {statistics.median(local_seconds):.2f}s, average {statistics.mean(local_seconds):.2f}s)")

os.makedirs("latency_results", exist_ok=True)
with open(f"latency_results/latency_results_{VERSION}.json", "w", encoding="utf-8") as f:
    json.dump({
        "project": PROJECT,
        "questions": len(questions),
        "traced_runs": len(latencies),
        "langsmith_latencies_seconds": [round(x, 3) for x in latencies],
        "local_seconds": [round(x, 3) for x in local_seconds],
    }, f, indent=2)
print(f"Saved to latency_results/latency_results_{VERSION}.json")

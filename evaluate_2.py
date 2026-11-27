# Evaluation of main_2.py: hybrid search (dense + BM25) with cross-encoder reranking
#
# 1. Runs every question in eval_questions.json through the same pipeline as main_2.py
# 2. Measures hit rate (was the right file retrieved?) and latency (seconds per question)
# 3. Scores the results with RAGAS: Context Precision, Context Recall, Faithfulness
#
# Run all questions :  python evaluate_2.py
# Run first 2 only  :  python evaluate_2.py 2
# Results are saved to evaluation_results/eval_results_2.csv

import os
import re
import sys
import json
import time
import statistics

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_google_genai import ChatGoogleGenerativeAI   # Gemini, used only as the RAGAS judge
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.documents import Document

from rank_bm25 import BM25Okapi                  # BM25 sparse retrieval
from sentence_transformers import CrossEncoder   # cross-encoder reranker

from ragas import evaluate, EvaluationDataset
from ragas.metrics import LLMContextPrecisionWithReference, LLMContextRecall, Faithfulness
from ragas.run_config import RunConfig

load_dotenv()

JUDGE_MODEL = "gemini-3.5-flash-lite"   # the LLM that RAGAS uses to give the scores
PAUSE = 20                            # seconds between questions (Groq free tier allows 8000 tokens per minute)


# ---------- Same pipeline as main_2.py ----------

embedding_model = OllamaEmbeddings(model="nomic-embed-text")

vectorstore = Chroma(
    persist_directory= "Chroma-DB",
    embedding_function=embedding_model
)

# Load every chunk once from Chroma (needed for the company names and for BM25)
stored = vectorstore.get(include=["documents", "metadatas"])
all_chunks = [
    Document(page_content=text, metadata=metadata)
    for text, metadata in zip(stored["documents"], stored["metadatas"])
]

# Company names come from the metadata saved in Chroma (nothing hardcoded)
COMPANIES = sorted({chunk.metadata["company"] for chunk in all_chunks if chunk.metadata.get("company")})


# ---------- BM25 sparse retrieval ----------

CANDIDATES = 10   # chunks taken from each search before reranking (10 dense + 10 BM25 = about 20)

def tokenize(text):
    return re.findall(r"\w+", text.lower())

# One keyword index for all chunks (None) and one for each company
bm25_indexes = {}
for company in [None] + COMPANIES:
    chunks = [c for c in all_chunks if company is None or c.metadata.get("company") == company]
    bm25_indexes[company] = (chunks, BM25Okapi([tokenize(c.page_content) for c in chunks]))


# ---------- Cross-encoder reranker ----------

reranker = CrossEncoder("BAAI/bge-reranker-v2-m3")


def hybrid_search(question, search_query, company, keep):
    # 1. Dense search in Chroma (by meaning), inside the company's chunks
    dense = vectorstore.similarity_search(
        search_query,
        k=CANDIDATES,
        filter={"company": company} if company else None
    )

    # 2. BM25 sparse retrieval (by exact keywords), inside the same company's chunks
    chunks, bm25 = bm25_indexes[company]
    sparse = bm25.get_top_n(tokenize(search_query), chunks, n=CANDIDATES)

    # 3. Merge both lists and drop duplicates
    candidates = list({doc.page_content: doc for doc in dense + sparse}.values())

    # 4. The cross-encoder scores each candidate against the full question
    scores = reranker.predict([(question, doc.page_content) for doc in candidates])
    ranked = sorted(zip(scores, candidates), key=lambda pair: pair[0], reverse=True)

    # 5. Keep only the best ones
    return [doc for _, doc in ranked[:keep]]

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

# Query rewriting: turn the question into a short, clean search phrase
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


def ask(query):
    """Answer one question. Returns the answer, the search phrase and the retrieved chunks."""

    # Metadata filtering: find every company named in the question
    companies = [c for c in COMPANIES if c in query.lower()]

    # Query rewriting: search with a clean phrase, not the raw question
    search_query = llm.invoke(rewrite_prompt.invoke({"question": query})).content.strip()

    # Hybrid search + reranker (same settings as main_2.py)
    keep = 6 if len(companies) <= 1 else 4   # 4 chunks each when comparing companies

    docs = []
    if companies:
        # One hybrid search per company, so every company named gets its own chunks
        for company in companies:
            docs.extend(hybrid_search(query, search_query, company, keep))
    else:
        # No company named: search everything
        docs = hybrid_search(query, search_query, None, keep)

    # Show the AI which company, topic and section each chunk comes from
    contexts = [
        f"[Company: {doc.metadata.get('company')} | Topic: {doc.metadata.get('topic')} | Section: {doc.metadata.get('section', '-')}]\n{doc.page_content}"
        for doc in docs
    ]

    final_prompt = prompt.invoke({
        "context" : "\n\n".join(contexts),
        "question": query
    })

    answer = llm.invoke(final_prompt).content
    return answer, search_query, docs, contexts


# ---------- Step 1: run the test questions ----------

with open("eval_questions.json", encoding="utf-8") as f:
    questions = json.load(f)

if len(sys.argv) > 1:
    questions = questions[:int(sys.argv[1])]

samples = []   # what RAGAS needs
rows = []      # our own numbers

for number, item in enumerate(questions, start=1):
    start = time.time()
    answer, search_query, docs, contexts = ask(item["question"])
    seconds = time.time() - start

    # Hit: every file that holds the answer appears in the retrieved chunks
    retrieved_files = {os.path.basename(doc.metadata["source"]) for doc in docs}
    hit = all(source in retrieved_files for source in item["sources"])

    print(f"[{number}/{len(questions)}] hit={hit} | {seconds:.1f}s | search: {search_query} | {item['question']}")

    samples.append({
        "user_input": item["question"],
        "retrieved_contexts": contexts,
        "response": answer,
        "reference": item["reference"],
    })
    rows.append({"search_query": search_query, "hit": hit, "seconds": round(seconds, 2)})

    if number < len(questions):
        time.sleep(PAUSE)

hit_rate = sum(row["hit"] for row in rows) / len(rows)
latencies = [row["seconds"] for row in rows]

print("\n===== Retrieval and speed =====")
print(f"Questions        : {len(rows)}")
print(f"Hit rate         : {hit_rate:.2f}  (right file retrieved in {sum(row['hit'] for row in rows)} of {len(rows)})")
print(f"Latency P50      : {statistics.median(latencies):.2f}s")
print(f"Latency average  : {statistics.mean(latencies):.2f}s")


# ---------- Step 2: RAGAS scores ----------

print("\nRunning RAGAS (slow on the Groq free tier, please wait)...")

result = evaluate(
    dataset=EvaluationDataset.from_list(samples),
    metrics=[LLMContextPrecisionWithReference(), LLMContextRecall(), Faithfulness()],
    llm=ChatGoogleGenerativeAI(model=JUDGE_MODEL, temperature=0, timeout=60, google_api_key=os.getenv("GEMINI_API_KEY")),
    run_config=RunConfig(max_workers=1, timeout=180, max_retries=10, max_wait=60),
)

table = result.to_pandas()
table["search_query"] = [row["search_query"] for row in rows]
table["hit"] = [row["hit"] for row in rows]
table["seconds"] = [row["seconds"] for row in rows]
os.makedirs("evaluation_results", exist_ok=True)
table.drop(columns=["retrieved_contexts"]).to_csv("evaluation_results/eval_results_2.csv", index=False)

print("\n===== RAGAS scores (0 to 1, higher is better) =====")
print(f"Context Precision : {table['llm_context_precision_with_reference'].mean():.3f}")
print(f"Context Recall    : {table['context_recall'].mean():.3f}")
print(f"Faithfulness      : {table['faithfulness'].mean():.3f}")
print("\nPer-question results saved to evaluation_results/eval_results_2.csv")

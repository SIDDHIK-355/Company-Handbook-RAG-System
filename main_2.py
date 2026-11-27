# Hybrid retrieval version: dense search + BM25 sparse retrieval + cross-encoder reranking
#
# Same as main_1.py (company metadata filter + query rewriting), but the search is:
#   1. Dense search in Chroma (by meaning)
#   2. BM25 sparse retrieval (by exact keywords)
#   3. Both lists are merged
#   4. A cross-encoder reranker scores every candidate against the question
#   5. Only the best chunks go to the AI

import re

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.documents import Document

from rank_bm25 import BM25Okapi                  # BM25 sparse retrieval
from sentence_transformers import CrossEncoder   # cross-encoder reranker

load_dotenv()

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
print("Companies in database:", COMPANIES)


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


llm = ChatGroq(model = "openai/gpt-oss-120b")

#prompt template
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

print("Rag system created (hybrid search: dense + BM25 + cross-encoder reranker)")

print("press 0 to exit ")

while True:
    query = input("You : ")
    if query == "0":
        break

    # Metadata filtering: find every company named in the question
    companies = [c for c in COMPANIES if c in query.lower()]

    # Query rewriting: search with a clean phrase, not the raw question
    search_query = llm.invoke(rewrite_prompt.invoke({"question": query})).content.strip()
    print(f"Searching for: {search_query}")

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
    context = "\n\n".join(
        [
            f"[Company: {doc.metadata.get('company')} | Topic: {doc.metadata.get('topic')} | Section: {doc.metadata.get('section', '-')}]\n{doc.page_content}"
            for doc in docs
        ]
    )

    final_prompt = prompt.invoke({
        "context" :context,
        "question": query
    })

    response = llm.invoke(final_prompt)

    print(f"\n AI: {response.content}")

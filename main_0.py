# Default similarity search version
#
# Same as main_1.py (company metadata filter + query rewriting),
# but the search is the default similarity search instead of MMR:
#   - similarity search returns the 6 closest chunks by meaning (4 per company when comparing)
# Use it to compare against main_1.py and show what MMR adds.

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate

load_dotenv()

embedding_model = OllamaEmbeddings(model="nomic-embed-text")

vectorstore = Chroma(
    persist_directory= "Chroma-DB",
    embedding_function=embedding_model
)

# Company names come from the metadata saved in Chroma (nothing hardcoded)
all_metadata = vectorstore.get(include=["metadatas"])["metadatas"]
COMPANIES = sorted({m["company"] for m in all_metadata if m.get("company")})
print("Companies in database:", COMPANIES)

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

print("Rag system created (default similarity search)")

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
        # One default search per company, so every company named gets its own chunks
        for company in companies:
            retriever = vectorstore.as_retriever(
                search_kwargs = {"k": keep, "filter": {"company": company}}
            )
            docs.extend(retriever.invoke(search_query))
    else:
        # No company named: default search across everything
        retriever = vectorstore.as_retriever(search_kwargs = {"k": keep})
        docs = retriever.invoke(search_query)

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

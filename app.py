# Streamlit app: ask questions about the handbooks of five companies.
# Same pipeline as main_1.py (company filter + query rewriting + MMR search).
#
# Run it with:  streamlit run app.py

import streamlit as st

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate

load_dotenv()

st.set_page_config(page_title="Company Handbook Q&A", page_icon="📘", layout="wide")

# Make everything bigger: larger text, a taller question box and a bigger Ask button
st.markdown(
    """
    <style>
    html, body, [class*="css"], .stMarkdown, .stRadio label, .stTextInput label { font-size: 1.25rem; }
    h1 { font-size: 3.6rem !important; }
    h3 { font-size: 2rem !important; }
    .stTextInput input { font-size: 1.4rem; padding: 1rem 1.1rem; height: 4rem; }
    .stButton button { font-size: 1.4rem; padding: 0.8rem 2.6rem; }
    .stRadio div[role="radiogroup"] { gap: 1.6rem; }
    [data-testid="stAlert"] { font-size: 1.2rem; }
    .block-container { padding-top: 3rem; max-width: 1400px; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- Load everything once ----------

@st.cache_resource
def load_system():
    vectorstore = Chroma(
        persist_directory="Chroma-DB",
        embedding_function=OllamaEmbeddings(model="nomic-embed-text"),
    )
    metadata = vectorstore.get(include=["metadatas"])["metadatas"]
    companies = sorted({m["company"] for m in metadata if m.get("company")})
    llm = ChatGroq(model="openai/gpt-oss-120b", temperature=0)
    return vectorstore, companies, llm


vectorstore, COMPANIES, llm = load_system()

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


def retrieve(search_query, companies):
    """Same search as main_1.py: MMR per named company, default search if none is named."""
    docs = []
    if companies:
        for company in companies:
            retriever = vectorstore.as_retriever(
                search_type="mmr",
                search_kwargs={
                    "k": 6 if len(companies) <= 1 else 4,
                    "fetch_k": 20,
                    "lambda_mult": 0.6,
                    "filter": {"company": company},
                },
            )
            docs.extend(retriever.invoke(search_query))
    else:
        docs = vectorstore.as_retriever(search_kwargs={"k": 6}).invoke(search_query)
    return docs


# ---------- Page ----------

st.title("📘 Company Handbook Q&A")
st.caption("Ask a question about the public employee handbooks of these companies.")

# Company names shown on the page
st.write("**Companies:** " + "  ·  ".join(c.title() for c in COMPANIES))

mode = st.radio(
    "Which company?",
    ["Detect from my question"] + [c.title() for c in COMPANIES],
    horizontal=True,
)

question = st.text_input("Your question", placeholder="e.g. How is profit split at Niteo?")

if st.button("Ask", type="primary") and question.strip():
    # 1. Which companies to search
    if mode == "Detect from my question":
        companies = [c for c in COMPANIES if c in question.lower()]
    else:
        companies = [mode.lower()]

    with st.spinner("Searching the handbooks..."):
        # 2. Rewrite the question into a clean search phrase
        search_query = llm.invoke(rewrite_prompt.invoke({"question": question})).content.strip()

        # 3. Search
        docs = retrieve(search_query, companies)

        # 4. Answer from the retrieved chunks
        context = "\n\n".join(
            f"[Company: {d.metadata.get('company')} | Topic: {d.metadata.get('topic')} | Section: {d.metadata.get('section', '-')}]\n{d.page_content}"
            for d in docs
        )
        answer = llm.invoke(prompt.invoke({"context": context, "question": question})).content

    # Which company the answer came from
    used = sorted({d.metadata.get("company", "?") for d in docs})
    st.subheader("Answer")
    st.markdown(answer)
    st.info("Searched: " + (", ".join(c.title() for c in companies) if companies else "all companies")
            + "   |   Sources from: " + ", ".join(c.title() for c in used))

    with st.expander(f"Sources ({len(docs)} chunks), search phrase: \"{search_query}\""):
        for d in docs:
            section = d.metadata.get("section") or "-"
            st.markdown(f"**{d.metadata.get('company', '?').title()}** · {d.metadata.get('topic', '?')} · {section}")
            st.caption(d.page_content[:500] + ("..." if len(d.page_content) > 500 else ""))
            st.divider()

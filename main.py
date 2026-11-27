# # from langchain.chat_models import init_chat_model
# # from langchain_google_genai import ChatGoogleGenerativeAI
# # from langchain_openai import ChatOpenAI 


# from dotenv import load_dotenv
# load_dotenv()

# from langchain_groq import ChatGroq
# # from langchain_community.document_loaders import TextLoader
# from langchain_core.prompts import ChatPromptTemplate
# from langchain_community.document_loaders import PyPDFLoader
# from langchain_text_splitters import RecursiveCharacterTextSplitter

   

# # data = PyPDFLoader("document loaders/GRU.pdf")
# # docs = data.load()

# # splitter = RecursiveCharacterTextSplitter(
# #     chunk_size = 1000,
# #     chunk_overlap = 200 
# # )

# # chunks = splitter.split_documents(docs)


# model = ChatGroq(model = "openai/gpt-oss-120b")


# template = ChatPromptTemplate.from_messages(
#     [
#         ("system","You are an AI that summarizes the text"),
#         ("human","{data}")
#     ]
# )   

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings
# from langchain_community.vectorstores import Chroma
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

print("Rag system created ")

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

    search_kwargs = {
        "k" : 10 if len(companies) <= 1 else 5,   # 5 chunks each when comparing companies
        "fetch_k": 20,
        "lambda_mult" :0.6
    }

    docs = []
    if companies:
        # One search per company, so every company named gets its own chunks
        for company in companies:
            retriever = vectorstore.as_retriever(
                search_type = "mmr",
                search_kwargs = {**search_kwargs, "filter": {"company": company}}
            )
            docs.extend(retriever.invoke(search_query))
    else:
        # No company named: search everything
        retriever = vectorstore.as_retriever(
            search_type = "mmr",
            search_kwargs = search_kwargs
        )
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
    
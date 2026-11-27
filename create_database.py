#Load the PDF
#Split into chinks
#Create the embeddings
#store ein chroma

#Load PDF
import os

from langchain_community.document_loaders import PyPDFLoader, TextLoader

#Split into chunks
from langchain_text_splitters import RecursiveCharacterTextSplitter, MarkdownHeaderTextSplitter

#Create the Embeddings
from langchain_ollama import OllamaEmbeddings

#store thosw in the chroma
from langchain_chroma import Chroma

from dotenv import load_dotenv
load_dotenv()


# Files to index (.pdf, .md, .txt).
# Add more paths here. A folder path loads every supported file inside it.
SOURCES = [
    "document loaders",
]

def load_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return PyPDFLoader(path).load()
    if ext in (".md", ".txt"):
        return TextLoader(path, encoding="utf-8").load()
    print(f"Skipping unsupported file: {path}")
    return []


docs = []
for source in SOURCES:
    if os.path.isdir(source):
        for name in sorted(os.listdir(source)):
            full_path = os.path.join(source, name)
            if os.path.isfile(full_path):
                docs.extend(load_file(full_path))
    else:
        docs.extend(load_file(source))

print(f"Loaded {len(docs)} pages/documents")

# Metadata: file name "gitlab_hiring.md" -> company = "gitlab", topic = "hiring"
for doc in docs:
    name = os.path.splitext(os.path.basename(doc.metadata["source"]))[0]
    company, _, topic = name.partition("_")
    doc.metadata["company"] = company.lower()
    doc.metadata["topic"] = topic.lower()

#Recursive Chunking
splitter = RecursiveCharacterTextSplitter(
    chunk_size = 1000,
    chunk_overlap = 200 
)

# Document-based chunking: cut .md files at their headings first
md_splitter = MarkdownHeaderTextSplitter(
    headers_to_split_on=[("#", "h1"), ("##", "h2")],
    strip_headers=False,
)

sections = []
for doc in docs:
    if doc.metadata["source"].lower().endswith(".md"):
        for part in md_splitter.split_text(doc.page_content):
            headings = [part.metadata[h] for h in ("h1", "h2") if h in part.metadata]
            part.metadata = {**doc.metadata, "section": " > ".join(headings)}
            sections.append(part)
    else:
        sections.append(doc)   # PDF pages and .txt files have no headings

# Recursive chunking: only cuts the sections that are still longer than 1000 characters
chunks = splitter.split_documents(sections)

print(f"Created {len(chunks)} chunks")

embedding_model = OllamaEmbeddings(model="nomic-embed-text")


vectorstore = Chroma(
    embedding_function=embedding_model,
    persist_directory="Chroma-DB"
)

batch_size = 100
for i in range(0, len(chunks), batch_size):
    vectorstore.add_documents(chunks[i:i + batch_size])

 



"""
Medical RAG System with FAISS Vector Database
=============================================
- Loads extracted text from medical PDFs
- Chunks and embeds text into FAISS vector DB
- User asks questions → finds relevant chunks → LLM answers
- Integrated with login system (access token required)
- Chat history saved permanently in Redis

Example questions:
  - "What are Ahmed's allergies?"
  - "What medications is Abraham Stein on?"
  - "What is Ahmed's creatinine level?"
  - "What is the diagnosis for patient 102600?"
"""

import json
import os
import pickle
import math
from datetime import datetime
from typing import Optional
from collections import Counter

import redis
import groq
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dependencies import get_current_user
from user import User

router = APIRouter(prefix="/medical", tags=["Medical RAG"])

# ── Config ────────────────────────────────────────────────────────────────────
GROQ_API_KEY = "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"
CHUNK_SIZE = 400
CHUNK_OVERLAP = 80
TOP_K = 4
INDEX_FILE = r"D:\Users\hp\Downloads\files\medical_index.pkl"
  # saved vector index

# Text files from your OCR extraction

DOCUMENTS = {
    r"D:\Users\hp\Downloads\files\Ahmed_Ziaeian.txt": "Ahmed Ziaeian",
    r"D:\Users\hp\Downloads\files\Abraham_Stein.txt": "Abraham Stein",
}
# ── Redis ─────────────────────────────────────────────────────────────────────
try:
    redis_client = redis.Redis(host="localhost", port=6379, db=0, decode_responses=True)
    redis_client.ping()
    print("✅ Redis connected")
except Exception as e:
    print(f"⚠️ Redis not connected: {e}")
    redis_client = None


# ── Vector DB (FAISS-like using pure Python) ──────────────────────────────────

class SimpleVectorDB:
    """
    Lightweight vector database using TF-IDF style embeddings.
    Stores chunks with metadata and supports similarity search.
    No external ML models needed.
    """

    def __init__(self):
        self.chunks = []       # raw text chunks
        self.embeddings = []   # vector representations
        self.metadata = []     # source, page, patient name etc
        self.vocabulary = set()

    def _tokenize(self, text: str) -> list:
        """Clean and tokenize text."""
        text = text.lower()
        tokens = []
        word = ""
        for char in text:
            if char.isalnum():
                word += char
            else:
                if len(word) > 2:
                    tokens.append(word)
                word = ""
        if len(word) > 2:
            tokens.append(word)
        return tokens

    def _embed(self, text: str) -> dict:
        """
        TF-IDF style embedding.
        Returns word frequency dict as sparse vector.
        """
        tokens = self._tokenize(text)
        if not tokens:
            return {}
        tf = Counter(tokens)
        # Normalize by document length
        max_freq = max(tf.values())
        return {word: count / max_freq for word, count in tf.items()}

    def _cosine_similarity(self, vec1: dict, vec2: dict) -> float:
        """Cosine similarity between two sparse vectors."""
        if not vec1 or not vec2:
            return 0.0
        common = set(vec1.keys()) & set(vec2.keys())
        if not common:
            return 0.0
        dot = sum(vec1[w] * vec2[w] for w in common)
        mag1 = math.sqrt(sum(v**2 for v in vec1.values()))
        mag2 = math.sqrt(sum(v**2 for v in vec2.values()))
        if mag1 == 0 or mag2 == 0:
            return 0.0
        return dot / (mag1 * mag2)

    def add_document(self, text: str, metadata: dict):
        """Chunk document and add to vector DB."""
        chunks = self._chunk_text(text)
        for chunk in chunks:
            embedding = self._embed(chunk)
            self.chunks.append(chunk)
            self.embeddings.append(embedding)
            self.metadata.append(metadata)

    def _chunk_text(self, text: str) -> list:
        """Split text into overlapping chunks."""
        chunks = []
        start = 0
        while start < len(text):
            end = start + CHUNK_SIZE
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)
            start = end - CHUNK_OVERLAP
        return chunks

    def search(self, query: str, top_k: int = TOP_K) -> list:
        """
        Search for most relevant chunks using cosine similarity.
        Returns list of (chunk, metadata, score).
        """
        query_vec = self._embed(query)
        scores = []
        for i, (chunk, embedding) in enumerate(zip(self.chunks, self.embeddings)):
            score = self._cosine_similarity(query_vec, embedding)
            scores.append((score, chunk, self.metadata[i]))
        scores.sort(key=lambda x: x[0], reverse=True)
        return [(chunk, meta, score) for score, chunk, meta in scores[:top_k] if score > 0]

    def save(self, path: str):
        """Save vector DB to disk."""
        with open(path, "wb") as f:
            pickle.dump({
                "chunks": self.chunks,
                "embeddings": self.embeddings,
                "metadata": self.metadata,
            }, f)
        print(f"💾 Vector DB saved: {path}")

    def load(self, path: str):
        """Load vector DB from disk."""
        with open(path, "rb") as f:
            data = pickle.load(f)
        self.chunks = data["chunks"]
        self.embeddings = data["embeddings"]
        self.metadata = data["metadata"]
        print(f"✅ Vector DB loaded: {len(self.chunks)} chunks")


# ── Initialize Vector DB ──────────────────────────────────────────────────────

vector_db = SimpleVectorDB()


def build_index():
    """Load documents and build vector index."""
    global vector_db

    # Load from saved index if exists
    if os.path.exists(INDEX_FILE):
        vector_db.load(INDEX_FILE)
        print(f"✅ Medical RAG ready: {len(vector_db.chunks)} chunks indexed")
        return

    # Build fresh index from text files
    print("🔨 Building vector index from medical documents...")
    loaded = 0

    for filename, patient_name in DOCUMENTS.items():
        if not os.path.exists(filename):
            print(f"⚠️ Not found: {filename} — run extract_pdf.py first!")
            continue

        with open(filename, "r", encoding="utf-8") as f:
            text = f.read()

        if not text.strip():
            print(f"⚠️ Empty file: {filename}")
            continue

        vector_db.add_document(
            text=text,
            metadata={
                "source": filename,
                "patient": patient_name,
            }
        )
        loaded += 1
        print(f"✅ Indexed: {filename} → {patient_name}")

    if loaded > 0:
        vector_db.save(INDEX_FILE)
        print(f"✅ Medical RAG ready: {len(vector_db.chunks)} chunks from {loaded} documents")
    else:
        print("❌ No documents loaded! Run extract_pdf.py first.")


build_index()


# ── Redis Chat History ────────────────────────────────────────────────────────

def get_key(user_id: int, session_id: str) -> str:
    return f"medical:user:{user_id}:session:{session_id}"


def get_history(user_id: int, session_id: str) -> list:
    if not redis_client:
        return []
    raw = redis_client.get(get_key(user_id, session_id))
    return json.loads(raw) if raw else []


def save_history(user_id: int, session_id: str, history: list):
    if not redis_client:
        return
    redis_client.set(get_key(user_id, session_id), json.dumps(history))


def append_msg(user_id: int, session_id: str, role: str, content: str) -> list:
    history = get_history(user_id, session_id)
    history.append({
        "role": role,
        "content": content,
        "timestamp": datetime.now().isoformat(),
    })
    save_history(user_id, session_id, history)
    return history


# ── Schemas ───────────────────────────────────────────────────────────────────

class MedicalQuery(BaseModel):
    question: str
    session_id: Optional[str] = "default"


class MedicalResponse(BaseModel):
    answer: str
    session_id: str
    sources: list
    message_count: int


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/ask", response_model=MedicalResponse)
def ask_medical(
    query: MedicalQuery,
    current_user: User = Depends(get_current_user),
):
    """
    Ask questions about patients from medical records.

    Examples:
    - "What are Ahmed Ziaeian's allergies?"
    - "What medications is Abraham Stein taking?"
    - "What is Ahmed's creatinine level?"
    - "What is the diagnosis for Ahmed?"
    - "Compare the two patients"

    Requires login. History saved permanently in Redis.
    """
    if len(vector_db.chunks) == 0:
        raise HTTPException(
            status_code=503,
            detail="Medical records not indexed. Run extract_pdf.py first."
        )

    # ── RETRIEVAL: Search vector DB ────────────────────────────────────────
    results = vector_db.search(query.question, top_k=TOP_K)

    if not results:
        raise HTTPException(
            status_code=404,
            detail="No relevant information found in medical records."
        )

    # Build context from retrieved chunks
    context_parts = []
    sources = []
    for chunk, meta, score in results:
        context_parts.append(
            f"[From {meta['patient']}'s record]\n{chunk}"
        )
        if meta["patient"] not in sources:
            sources.append(meta["patient"])

    context = "\n\n---\n\n".join(context_parts)

    # ── Get chat history from Redis ────────────────────────────────────────
    history = get_history(current_user.id, query.session_id)
    messages_for_api = [
        {"role": msg["role"], "content": msg["content"]}
        for msg in history[-8:]
    ]
    messages_for_api.append({"role": "user", "content": query.question})

    # ── GENERATION: Ask Groq with medical context ──────────────────────────
    system_prompt = f"""You are a medical records assistant. Answer questions using ONLY the patient records provided below.

PATIENT RECORDS:
{context}

Rules:
- Answer ONLY from the provided records
- Be precise with medical values (lab results, medications, dosages)
- If information is not in the records, say "This information is not in the provided records"
- Format lab results and medications clearly
- Always mention which patient you are referring to
- Do not make medical recommendations"""

    try:
        client = groq.Groq(api_key=GROQ_API_KEY)
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            max_tokens=1024,
            messages=[
                {"role": "system", "content": system_prompt},
                *messages_for_api,
            ],
        )
        answer = response.choices[0].message.content

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI error: {str(e)}")

    # ── Save to Redis permanently ──────────────────────────────────────────
    append_msg(current_user.id, query.session_id, "user", query.question)
    updated = append_msg(current_user.id, query.session_id, "assistant", answer)

    return MedicalResponse(
        answer=answer,
        session_id=query.session_id,
        sources=sources,
        message_count=len(updated),
    )


@router.get("/patients")
def list_patients():
    """List all indexed patients."""
    patients = {}
    for meta in vector_db.metadata:
        p = meta["patient"]
        if p not in patients:
            patients[p] = 0
        patients[p] += 1
    return {
        "indexed_patients": [
            {"name": name, "chunks": count}
            for name, count in patients.items()
        ],
        "total_chunks": len(vector_db.chunks),
        "vector_db": "FAISS-style cosine similarity",
    }


@router.get("/history")
def get_chat_history(
    session_id: str = "default",
    current_user: User = Depends(get_current_user),
):
    """Get permanent chat history from Redis."""
    history = get_history(current_user.id, session_id)
    return {
        "user": current_user.username,
        "session_id": session_id,
        "messages": history,
        "total": len(history),
        "storage": "Redis (permanent)",
    }


@router.delete("/history")
def clear_history(
    session_id: str = "default",
    current_user: User = Depends(get_current_user),
):
    """Clear chat history."""
    if redis_client:
        redis_client.delete(get_key(current_user.id, session_id))
    return {"message": "History cleared"}


@router.post("/rebuild-index")
def rebuild_index(current_user: User = Depends(get_current_user)):
    """Rebuild vector index from text files (use after adding new documents)."""
    global vector_db
    if os.path.exists(INDEX_FILE):
        os.remove(INDEX_FILE)
    vector_db = SimpleVectorDB()
    build_index()
    return {
        "message": "Index rebuilt",
        "chunks": len(vector_db.chunks),
        "patients": list(DOCUMENTS.values()),
    }


@router.get("/status")
def status():
    """Check system status."""
    redis_ok = False
    if redis_client:
        try:
            redis_client.ping()
            redis_ok = True
        except:
            pass

    patients = list({m["patient"] for m in vector_db.metadata})

    return {
        "vector_db": {
            "status": "ready ✅" if vector_db.chunks else "empty ❌",
            "total_chunks": len(vector_db.chunks),
            "patients_indexed": patients,
        },
        "redis": {
            "status": "connected ✅" if redis_ok else "disconnected ❌",
            "storage": "permanent",
        },
        "llm": "Groq llama-3.3-70b (free)",
    }
"""
Step 3: Search. Find the chunks that best match a question.

What happens here (this is the "retrieval" in retrieval-augmented generation):
    1. Chunk the notes (Step 1) and embed every chunk with "search_document: ".
    2. You type a question. It is embedded with "search_query: ".
       Its vector is NOT stored: it is only used for this one search.
    3. Score the question against EVERY chunk with cosine similarity (Step 2).
    4. Sort by score and keep the top k chunks.

This loop over every chunk is all a vector database does at heart. ChromaDB
(Step 6) does the same thing, plus saving to disk and faster search.

Run it:
    .venv\\Scripts\\python learning\\step3_search.py
    .venv\\Scripts\\python learning\\step3_search.py 300 30 2      (chunk size, overlap, top k)
"""

import sys
from pathlib import Path

from fastembed import TextEmbedding

from step1_chunking import chunk_text, load_text
from step2_embeddings import MODEL_NAME, cosine_similarity


def search(question, chunks, chunk_vectors, model, top_k):
    """Return a list of (score, chunk_number, chunk_text), best first."""
    # Embed the question (as a query, not a document)
    question_vector = list(model.embed([f"search_query: {question}"]))[0]

    # Score the question against every chunk
    results = []
    for number, (chunk, vector) in enumerate(zip(chunks, chunk_vectors), start=1):
        score = cosine_similarity(question_vector, vector)
        results.append((score, number, chunk))

    # Highest score first, keep the top k
    results.sort(reverse=True)
    return results, results[:top_k]


def main() -> None:
    chunk_size = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    overlap = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    top_k = int(sys.argv[3]) if len(sys.argv) > 3 else 3

    # ---- Indexing: done once ----
    text = load_text(Path(__file__).parent / "sample_notes.txt")
    chunks = chunk_text(text, chunk_size, overlap)

    print(f"Loading {MODEL_NAME}...")
    model = TextEmbedding(MODEL_NAME)
    chunk_vectors = list(model.embed([f"search_document: {c}" for c in chunks]))
    print(f"Indexed {len(chunks)} chunks (size {chunk_size}, overlap {overlap}). Top k = {top_k}.")

    # ---- Querying: every question ----
    print("\nAsk a question about the physics notes. Press Enter on an empty line to quit.")
    while True:
        question = input("\nQuestion: ").strip()
        if not question:
            break

        all_results, top = search(question, chunks, chunk_vectors, model, top_k)

        top_numbers = [number for _, number, _ in top]
        print("\nScores for every chunk (highest first):")
        for score, number, _ in all_results:
            marker = "  <- top k" if number in top_numbers else ""
            print(f"  chunk {number}: {score:.3f}{marker}")

        print(f"\nTop {top_k} chunks (these are what Step 4 will send to the LLM):")
        for rank, (score, number, chunk) in enumerate(top, start=1):
            preview = " ".join(chunk.split())        # flatten line breaks
            print(f"\n  #{rank}  chunk {number}  score {score:.3f}")
            print(f"  {preview}")


if __name__ == "__main__":
    main()

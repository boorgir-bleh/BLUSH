"""
Step 6: Store everything in ChromaDB, then ask questions about ALL your files.

The first run embeds every file in documents/ and saves it in blush_db/.
Run it again: nothing is re-embedded (watch the "Indexing took" time drop).
Edit, add or delete a file in documents/, run again: only that file changes.

Commands while asking questions:
    /only biology.pdf, marks.xlsx    search only these files (a metadata filter)
    /all                             search every file again
    /files                           list the files in the database

Run it:
    .venv\\Scripts\\python learning\\step6_store.py
    .venv\\Scripts\\python learning\\step6_store.py 500 50 3     (chunk size, overlap, top k)
Without an API key it still works: it shows the retrieved chunks, no answer.
"""

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))   # so these scripts can use ../core.py

import sys
import time
from pathlib import Path

from fastembed import TextEmbedding

import core as llm
import core as store
from step2_embeddings import MODEL_NAME
from step4_answer import MIN_SCORE, SYSTEM_PROMPT

DOCUMENTS = Path(__file__).parent / "documents"


def build_prompt(question, hits):
    excerpts = "\n\n".join(
        f'<excerpt chunk="{i}" source="{h["source"]}, {h["location"]}">\n{h["text"]}\n</excerpt>'
        for i, h in enumerate(hits, start=1)
    )
    return f"Document excerpts:\n\n{excerpts}\n\nQuestion: {question}"


def main() -> None:
    chunk_size = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    overlap = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    top_k = int(sys.argv[3]) if len(sys.argv) > 3 else 3

    if not DOCUMENTS.exists():
        print("No documents/ folder yet. Run:  .venv\\Scripts\\python learning\\make_samples.py")
        return

    print(f"Loading {MODEL_NAME}...")
    embedder = TextEmbedding(MODEL_NAME)
    collection = store.open_collection(Path(__file__).parent / "blush_db")

    start = time.perf_counter()
    c = store.index_folder(collection, DOCUMENTS, embedder, chunk_size, overlap)
    took = time.perf_counter() - start
    print(f"Files: {c['added']} added, {c['updated']} updated, {c['unchanged']} unchanged, "
          f"{c['removed']} removed. Chunks embedded this run: {c['chunks_embedded']}.")
    print(f"Indexing took {took:.1f}s. The database holds {collection.count()} chunks.")

    has_key = llm.missing_key() is None
    if not has_key:
        print(f"\n(No API key for {llm.LLM_PROVIDER}: showing retrieved chunks only, no answers.)")

    sources = None   # None = all files
    print("\nAsk about your documents. Commands: /only <files>, /all, /files. Empty line quits.")
    while True:
        question = input("\nQuestion: ").strip()
        if not question:
            break
        if question == "/files":
            print("\n".join(sorted(store.stored_fingerprints(collection))))
            continue
        if question == "/all":
            sources = None
            print("Searching all files.")
            continue
        if question.startswith("/only"):
            sources = [s.strip() for s in question[len("/only"):].split(",") if s.strip()]
            print(f"Searching only: {', '.join(sources)}")
            continue

        hits = store.search(collection, embedder, question, top_k, sources)
        if not hits:
            print("No chunks found (check the file names in /only).")
            continue
        for i, h in enumerate(hits, start=1):
            print(f"  [chunk {i}] {h['score']:.3f}  {h['source']}, {h['location']}")

        if hits[0]["score"] < MIN_SCORE:
            print(f"\nI don't know. The documents don't cover that. "
                  f"(Best score {hits[0]['score']:.3f} < {MIN_SCORE}, LLM not called.)")
            continue
        if not has_key:
            print("\nTop chunk:\n  " + " ".join(hits[0]["text"].split())[:300])
            continue
        try:
            answer = llm.ask_llm(SYSTEM_PROMPT, build_prompt(question, hits))
        except llm.LLMError as e:
            print(e)
            continue
        print(f"\nAnswer:\n{answer}")


if __name__ == "__main__":
    main()

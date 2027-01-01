"""
Step 2: Turn text into embeddings.

What is an embedding?
    An embedding model reads a piece of text and outputs a list of numbers
    (a "vector"). Nomic Embed outputs 768 numbers for any text you give it.
    You can picture each vector as a point in a 768-dimensional "meaning space":
    texts with similar meanings land close together, unrelated texts land far apart.

How do we measure "close"?
    Cosine similarity: it compares the direction two vectors point in.
        cosine = (A · B) / (|A| × |B|)
    A · B is the dot product (multiply matching numbers, add them all up).
    |A| is the length of vector A.
    The result is between -1 and 1. Higher = more similar meaning.

Why the prefixes?
    Nomic was trained to expect "search_document: " in front of text being
    stored and "search_query: " in front of questions. Leaving them out makes
    search results worse.

Run it (the first run downloads the model, about 130 MB):
    .venv\\Scripts\\python learning\\step2_embeddings.py
"""

import numpy as np
from fastembed import TextEmbedding

from step1_chunking import chunk_text, load_text
from pathlib import Path

# "-Q" = quantized: a compressed copy of nomic-embed-text-v1.5 (0.13 GB instead
# of 0.52 GB) with almost the same quality. Remove "-Q" to use the full model.
MODEL_NAME = "nomic-ai/nomic-embed-text-v1.5-Q"


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """(A · B) / (|A| × |B|), written out so you can see the formula."""
    dot_product = np.dot(a, b)
    length_a = np.linalg.norm(a)
    length_b = np.linalg.norm(b)
    return float(dot_product / (length_a * length_b))


def main() -> None:
    print(f"Loading {MODEL_NAME} (downloads on first run, then takes a few seconds)...")
    model = TextEmbedding(MODEL_NAME)

    # ---- Part 1: what does an embedding look like? ----
    vector = list(model.embed(["search_document: dog"]))[0]
    print(f"\n'dog' became a vector of {len(vector)} numbers.")
    print("First 8 of them:", np.round(vector[:8], 3))

    # ---- Part 2: the checkpoint, do similar meanings score higher? ----
    words = ["dog", "puppy", "invoice"]
    vectors = list(model.embed([f"search_document: {w}" for w in words]))
    dog, puppy, invoice = vectors

    print("\nCosine similarity (higher = closer in meaning):")
    print(f"  dog   vs puppy   : {cosine_similarity(dog, puppy):.3f}")
    print(f"  dog   vs invoice : {cosine_similarity(dog, invoice):.3f}")
    print(f"  puppy vs invoice : {cosine_similarity(puppy, invoice):.3f}")

    # ---- Part 3: embed the chunks from Step 1 ----
    text = load_text(Path(__file__).parent / "sample_notes.txt")
    chunks = chunk_text(text, chunk_size=500, overlap=50)
    chunk_vectors = list(model.embed([f"search_document: {c}" for c in chunks]))
    print(f"\nEmbedded {len(chunks)} chunks from sample_notes.txt, "
          f"each into {len(chunk_vectors[0])} numbers.")
    print("Step 3 will compare a question's vector against these to find the best chunk.")

    # ---- Part 4: try your own pairs ----
    print("\nNow try your own. Type two words or sentences; press Enter on an empty line to quit.")
    while True:
        first = input("\nFirst text : ").strip()
        if not first:
            break
        second = input("Second text: ").strip()
        if not second:
            break
        a, b = list(model.embed([f"search_document: {first}", f"search_document: {second}"]))
        print(f"Similarity: {cosine_similarity(a, b):.3f}")


if __name__ == "__main__":
    main()

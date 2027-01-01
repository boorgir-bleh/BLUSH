"""
Step 1: Load one text file and split it into chunks.

Why chunk at all?
    An LLM can only read a limited amount of text at once, and search works
    better on small focused pieces than on a whole document. So we cut the
    document into "chunks" and later search for the chunks that best match a
    question.

Why overlap?
    If we cut every 500 characters exactly, a sentence sitting on a boundary
    gets split in half, and neither chunk has the full sentence. Repeating the
    last few characters of one chunk at the start of the next (the "overlap")
    makes that less likely to lose information.

Run it:
    python step1_chunking.py
    python step1_chunking.py sample_notes.txt 300 30
"""

import sys
from pathlib import Path


def load_text(path: Path) -> str:
    """Read a plain text file and return its contents as one string."""
    return path.read_text(encoding="utf-8", errors="ignore")


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """
    Split text into chunks of `chunk_size` characters.
    Each new chunk starts `chunk_size - overlap` characters after the last one,
    so neighbouring chunks share `overlap` characters.
    """
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    chunks = []
    step = chunk_size - overlap   # how far we move forward each time
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        start += step
    return chunks


def main() -> None:
    # Command-line arguments, with defaults: file, chunk size, overlap
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "sample_notes.txt"
    chunk_size = int(sys.argv[2]) if len(sys.argv) > 2 else 500
    overlap = int(sys.argv[3]) if len(sys.argv) > 3 else 50

    text = load_text(path)
    chunks = chunk_text(text, chunk_size, overlap)

    print(f"File: {path.name}")
    print(f"Total characters: {len(text)}")
    print(f"Chunk size: {chunk_size}, overlap: {overlap}")
    print(f"Number of chunks: {len(chunks)}\n")

    for i, chunk in enumerate(chunks, start=1):
        print(f"----- Chunk {i} ({len(chunk)} chars) -----")
        print(chunk)
        print()


if __name__ == "__main__":
    main()

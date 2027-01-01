"""
Step 5: Load every supported file in documents/ and chunk it.

Chunking now happens INSIDE each section (a page, a slide, a row), so every
chunk keeps its metadata: which file it came from and where in that file.
That is what lets Blush later say "physics_notes.txt" or "biology.pdf, page 2".

Run it:
    .venv\\Scripts\\python learning\\make_samples.py          (once, creates sample files)
    .venv\\Scripts\\python learning\\step5_file_types.py
"""

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))   # so these scripts can use ../core.py

from pathlib import Path

from core import SUPPORTED, load_file
from step1_chunking import chunk_text

DOCUMENTS = Path(__file__).parent / "documents"


def load_and_chunk(folder: Path, chunk_size=500, overlap=50) -> list[dict]:
    """Every chunk is {"text", "source", "location"}."""
    chunks = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in SUPPORTED:
            print(f"Skipping {path.name} (unsupported type)")
            continue
        for section in load_file(path):
            for piece in chunk_text(section["text"], chunk_size, overlap):
                chunks.append({"text": piece, "source": section["source"], "location": section["location"]})
    return chunks


def main() -> None:
    if not DOCUMENTS.exists():
        print("No documents/ folder yet. Run:  .venv\\Scripts\\python learning\\make_samples.py")
        return

    chunks = load_and_chunk(DOCUMENTS)

    print(f"\nLoaded {len(chunks)} chunks from {len({c['source'] for c in chunks})} files.\n")
    shown = set()
    for c in chunks:
        if c["source"] in shown:
            continue
        shown.add(c["source"])
        count = sum(1 for x in chunks if x["source"] == c["source"])
        print(f"===== {c['source']}  ({count} chunks) =====")
        print(f"First chunk, from {c['location']}:")
        print("  " + " ".join(c["text"].split())[:300])
        print()


if __name__ == "__main__":
    main()

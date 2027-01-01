# blush_

**Brain Library for Understanding Stored Handouts**: ask questions about your own documents and get answers that cite the exact passage they came from.

Blush is a retrieval-augmented generation (RAG) app, built step by step as a learning project. It comes as a Windows desktop app and as a small website.

## What it does

- Reads PDF, Word, PowerPoint, Excel, CSV, text and Markdown files
- Splits them into chunks, embeds them locally with Nomic Embed v1.5 and stores them in ChromaDB
- For each question, finds the best-matching chunks in the files you tick, and has an LLM (Google Gemini by default, Claude as an option) answer from those chunks only
- Cites every fact as `[1]`, `[2]`; click a citation to see the source document with the passage highlighted
- Says "I don't know" without calling the LLM when nothing scores above a similarity cutoff (0.58, chosen by evaluation)

## How it works

```
indexing    file ─► sections (page, slide, row…) ─► 500-char chunks, 50 overlap
                 ─► Nomic embeddings (768 numbers, run locally) ─► ChromaDB
answering   question ─► embed ─► top 3 chunks (ticked files only)
                 ─► best score < 0.58 ? "I don't know" : LLM with the chunks ─► cited answer
```

Unchanged files are skipped on re-index using a SHA-256 fingerprint of the file and the chunk settings.

## Chunking strategies

The desktop app offers three strategies under Settings > Developer:

- **Fixed size:** 500 characters with 50 overlap (the default)
- **Semantic:** embed each sentence and cut where neighbouring sentences' similarity drops most (lowest 25%), capped at 500 characters
- **Parent-child:** search small ~166-character children for precision, but send the AI their 500-character parent for context, with duplicate parents merged

## Project layout

| Path | What it is |
| --- | --- |
| `core.py` | The pipeline: settings and system prompt, chunking, file loaders, ChromaDB store, LLM calls |
| `app.py` | Desktop app (PySide6): library, chats, cited answers, source pane, setup wizard, developer settings |
| `web/` | Website: FastAPI backend (`server.py`), security layer (`security.py`), HTML/CSS/JS page |
| `learning/` | The seven learning steps, each runnable on its own, plus sample documents and an evaluation set |

## Run it (Windows)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

- **Desktop app:** double-click `Blush.bat`. A first-run wizard helps you get a free Gemini API key. The key is stored in Windows Credential Manager, never in a file.
- **Website on your computer:** install `requirements-web.txt` too, set `$env:GEMINI_API_KEY`, then double-click `Blush Web.bat` and open http://127.0.0.1:8000.
- **Learning steps:** for example `.venv\Scripts\python learning\step1_chunking.py`. Run `learning\make_samples.py` first to create the sample documents.

## Evaluation

`learning/step7_evaluate.py` runs 20 answerable and 6 unanswerable questions across chunk sizes, top-k values and cutoffs. With 500-character chunks: hit@1 19/20, hit@3 19/20, hit@5 20/20, MRR 0.96. The 0.58 cutoff blocks 5 of 6 off-topic questions and none of the real ones.

| Strategy (500/50) | Chunks | hit@1 | hit@3 | MRR |
| --- | --- | --- | --- | --- |
| Fixed | 18 | 19/20 | 19/20 | 0.96 |
| Semantic | 22 | 16/20 | 19/20 | 0.89 |
| Parent-child | 31 | 19/20 | 19/20 | 0.96 |

On these short, well-structured sample documents, fixed-size chunking is as good or better. The loaders already split by page, slide, row and heading, so semantic splitting has little left to find. The website therefore keeps fixed-size, and the others stay options for long, unstructured documents.

## Website security

Documents are private to each visitor and deleted after 3 hours. The site has per-visitor, per-IP and global question limits, rate limiting, upload size and zip-bomb checks, safe filenames, a strict Content Security Policy, and a system prompt that treats document text as content, never as instructions.

## Built with

Python · PySide6 · FastAPI · ChromaDB · fastembed (Nomic Embed v1.5) · Google Gemini / Anthropic Claude

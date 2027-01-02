# blush_

**Brain Library for Understanding Stored Handouts**: ask questions about your own documents and get answers that cite the exact passage they came from.

Blush is a retrieval-augmented generation (RAG) app, built step by step as a learning project. It comes as a Windows desktop app and as a small website.

**New here? Read [OVERVIEW.md](OVERVIEW.md)**, a five-minute tour of what Blush does, how it works and how it was evaluated.

![The Blush website: an answer with a citation, and the cited passage highlighted in the source file](screenshots/website.png)

| Desktop app | Developer settings |
| --- | --- |
| ![The Blush desktop app with library, chat and highlighted source](screenshots/desktop.png) | ![Settings, Developer tab: chunking strategy, size, search mode, top k, cutoff and answer length](screenshots/desktop_settings.png) |

## What it does

- Reads PDF, Word, PowerPoint, Excel, CSV, text and Markdown files
- Splits them into chunks, embeds them locally with Nomic Embed v1.5 and stores them in ChromaDB
- For each question, finds the best-matching chunks in the files you tick, and has an LLM (Google Gemini by default, Claude as an option) answer from those chunks only
- Cites every fact as `[1]`, `[2]`; click a citation to see the source document with the passage highlighted
- Answers show real **bold**, headings and bullets, and their length is a setting (short, medium or long)
- A calm, dark-first interface on the website and the desktop app: keyboard shortcuts (Ctrl+K searches every action), visible focus rings, inline hints when something is missing, loading and success states, and no motion if your system asks for reduced motion
- Says "I don't know" without calling the LLM when nothing scores above a similarity cutoff (0.58, chosen by evaluation), and the prompt makes the LLM say it too when the passages don't contain the answer

## How it works

```
indexing    file ─► sections (page, slide, row…) ─► 800-char parents ─► ~266-char children (embedded)
                 ─► Nomic embeddings (768 numbers, run locally) ─► ChromaDB
answering   question ─► embed ─► best children ─► their top 3 parents (ticked files only)
                 ─► best score < 0.58 ? "I don't know" : LLM with the chunks ─► cited answer
```

Unchanged files are skipped on re-index using a SHA-256 fingerprint of the file and the chunk settings.

## Chunking strategies

Three strategies are built in. The desktop app lets you switch under Settings > Developer:

- **Parent-child (the default, 800 / 80):** search small ~266-character children for precision, but send the AI their 800-character parent for context, with duplicate parents merged
- **Semantic:** embed each sentence and cut where neighbouring sentences' similarity drops most (lowest 25%), capped at the chunk size
- **Fixed size:** cut every N characters with overlap

## Project layout

| Path | What it is |
| --- | --- |
| `core.py` | The pipeline: settings and system prompt, chunking, file loaders, ChromaDB store, LLM calls |
| `app.py` | Desktop app (PySide6): library, chats, cited answers, source pane, setup wizard, developer settings |
| `fonts/`, `web/static/fonts/` | The bundled typefaces: Inter for text and Fraunces for the logo and headings (both SIL Open Font License) |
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

`learning/step7_evaluate.py` runs 45 questions: 36 answerable and 9 off-topic. They cover short, tidy notes and a long, rambling lecture transcript with no headings, and include near-miss off-topic questions (for example, asking about the telephone in a lecture about the steam engine). It compares strategies, chunk sizes, top-k values and cutoffs.

| Setup | hit@1 | MRR | Long transcript hit@1 |
| --- | --- | --- | --- |
| **Parent-child 800** (default) | **35/36** | **0.98** | **16/16** |
| Semantic 800 | 35/36 | 0.98 | 16/16 |
| Fixed 1000 | 34/36 | 0.96 | not run |
| Fixed 500 (original default) | 31/36 | 0.92 | 13/16 |

**Why parent-child over semantic:** they tied on accuracy. Parent-child indexes about twice as fast, because semantic embeds every sentence to find topic shifts. It also has no threshold to tune, and its results stayed stable between runs. It's never worse than fixed-size on short documents either.

**Hybrid search (BM25 keywords + embeddings, merged with reciprocal rank fusion)** is built in as a desktop option (Settings > Developer > Search). Re-running every strategy and size with it, it didn't beat meaning-only search: parent-child 800 went from 35/36 to 33/36, and the best setups stayed the same. The questions are paraphrases, and keyword matching pulled in passages that share the question's words but not its answer. It would suit exact-term lookups (codes, IDs), so it's an option, not the default.

**What the tests exposed:** near-miss off-topic questions score 0.57–0.72, overlapping the lowest real answer (0.59). So the similarity cutoff alone blocks only the obvious ones (4 of 9). The second layer is the system prompt's "I don't know" rule, checked with a live Gemini call. A near-miss question that passed the cutoff at 0.588 got *"I don't know. The documents don't cover that."*

## Website security

Documents are private to each visitor and deleted after 3 hours. The site has per-visitor, per-IP and global question limits, rate limiting, upload size and zip-bomb checks, safe filenames, a strict Content Security Policy, and a system prompt that treats document text as content, never as instructions.

## Built with

Python · PySide6 · FastAPI · ChromaDB · fastembed (Nomic Embed v1.5) · Google Gemini / Anthropic Claude

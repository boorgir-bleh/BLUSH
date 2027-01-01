# Blush on the web

**Blush** (Brain Library for Understanding Stored Handouts) lets you upload documents and ask questions about them. It finds the passages that answer your question, asks an AI to write a short answer, and shows exactly where each part of the answer came from.

This is the website version of the Blush desktop app. Both use the same retrieval-augmented generation (RAG) pipeline.

## What visitors can do

- Upload PDF, Word, PowerPoint, Excel, CSV, text and Markdown files, using the button or by dragging them onto the page.
- Tick or untick files to choose which ones are searched.
- Ask questions. Answers cite their sources as `[chunk N]`.
- Click a citation to open the whole document, scrolled to the passage and highlighted.
- Switch between the midnight (dark navy) and paper (light) themes. Pink is the only accent colour.
- Download the desktop app (**⬇ Get the desktop app**). The website is temporary, while the desktop app saves your library and chats on your own computer.
- Use the developer settings: top k, minimum score, and a debug view of the retrieved chunks and their scores.

## How it works

```
upload ─► read the file (core.py) ─► split into chunks (500 characters, 50 overlap)
       ─► embed each chunk (Nomic Embed v1.5, runs on the server) ─► store in ChromaDB

question ─► embed it ─► cosine similarity search over the ticked files ─► top k chunks
         ─► best score below the cutoff (0.58)?  yes: "I don't know" (the AI is not called)
                                                 no: send the question + chunks to Gemini
         ─► answer with [chunk N] citations
```

| Part | Technology |
| --- | --- |
| Backend | FastAPI (Python): `web/server.py` |
| Frontend | Plain HTML, CSS and JavaScript: `web/static/` |
| Embeddings | `nomic-ai/nomic-embed-text-v1.5-Q` via fastembed, run locally on the server |
| Vector database | ChromaDB, with one collection per visitor |
| Answers | Google Gemini (default `gemini-3.5-flash-lite`) |

The shared pipeline is one file, `core.py`, one folder up in `BLUSH/`. Both the website and the desktop app (`app.py`) use it.

## Privacy and limits

- **Each visitor's files are private.** A random id in a cookie links a visitor to their own folder and their own ChromaDB collection. No visitor can see or search another's files.
- **Files are temporary.** They are deleted after `SESSION_HOURS` (default 3) without activity, or straight away with the **Delete my files** button. No accounts and no passwords.
- **What leaves the server:** only the question and the few matching passages are sent to Google Gemini. Whole documents are never sent.
- **The API key stays on the server.** It is never sent to the browser.
- **Daily question limits** protect the free Gemini quota. Questions blocked by the cutoff, and failed requests, don't count.
- **Upload limits:** a maximum size per file, a maximum size per visitor, and a maximum number of files. File names are cleaned so an upload can't escape its folder.

## Run it on your computer

From the `BLUSH` folder:

```powershell
.venv\Scripts\python -m pip install -r requirements-web.txt
$env:GEMINI_API_KEY = "your-key"     # optional: without it, the key saved by the desktop app is used
.venv\Scripts\python -m uvicorn web.server:app --reload
```

Then open http://127.0.0.1:8000. You can also double-click **Blush Web.bat**.

## Settings (environment variables)

| Variable | Default | What it does |
| --- | --- | --- |
| `GEMINI_API_KEY` | none | Your Gemini key. **Required on a server.** |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Which Gemini model writes the answers |
| `QUESTIONS_PER_VISITOR` | 20 | Questions each visitor can ask per day |
| `QUESTIONS_TOTAL` | 300 | Questions the whole site can answer per day |
| `SESSION_HOURS` | 3 | How long files are kept without activity |
| `MAX_FILE_MB` | 10 | Largest single upload |
| `MAX_SESSION_MB` | 30 | Total upload space per visitor |
| `MAX_FILES` | 20 | Most files per visitor |
| `BLUSH_WEB_DATA` | `BLUSH/web_data` | Where uploads and the database are kept |
| `DESKTOP_DOWNLOAD_URL` | none | Link to the desktop app's `.exe`, for example on GitHub Releases. Until it is set, the download window says "coming soon". |

## Putting it online

The website isn't hosted online. It needs a running Python server (for file parsing, the embedding model, ChromaDB and the secret Gemini key), and the free host we planned on, Hugging Face Spaces, now charges for that (Docker Spaces need paid credit). So Blush runs locally with `Blush Web.bat`, and the project is shared as a GitHub repository with screenshots and a demo video.

To host it later, use a service that runs Python or containers (Render, Railway, Fly.io, a small cloud server). Set `GEMINI_API_KEY` as a **secret** in the host's settings, never in the code, and `TRUST_PROXY=1` if the host puts a proxy in front. The embedding model needs roughly 0.5 to 1 GB of memory, so a free plan with only 512 MB may be too small.

## Known limitations

- Fixed-size chunking only. Recursive, semantic and other strategies are planned.
- Questions about a whole table (highest, total, average) are a weak spot of plain retrieval.
- Scanned PDFs (images of text) aren't read yet. That needs OCR.
- Question counts are kept in memory, so they reset if the server restarts.
- Visitors without cookies get a new session on every request.

# Blush in five minutes

This page explains what Blush is, how it works, what was decided along the way and why, and where everything lives. For setup commands and the full results, see the [README](README.md).

## What Blush is

**Blush** (Brain Library for Understanding Stored Handouts) lets you ask questions about your own documents, such as lecture notes, handouts, slides or spreadsheets, and get answers that come **only** from those documents.

Every answer cites where it came from, like `[1]` and `[2]`. Click a citation and the original document opens with the exact passage highlighted, so you can check the answer instead of trusting the AI.

It comes in two forms that share the same engine:

- **A Windows desktop app.** Your files, chats and settings stay on your computer.
- **A small website.** Anyone can try it in a browser without installing anything. Each visitor's files are private and deleted after 3 hours.

## Why it was built

I built Blush as a learning project, one step at a time, to understand **retrieval-augmented generation (RAG)** properly instead of relying on a framework to hide the details. RAG is the standard way to make an AI answer from your own material: find the relevant passages first, then give only those to the AI.

The seven learning steps are in `learning/`, and each one runs on its own: chunking, embeddings, search, answering, file types, storage and evaluation. Everything the app does grew out of those steps.

## How it works

There are two phases.

**1. Indexing (once per file).**
- Each file type has its own loader that keeps its structure: PDF pages, slides, spreadsheet rows (as sentences with their headers) and Markdown sections.
- The text is cut into **chunks**. Each chunk is turned into an **embedding**: 768 numbers that capture its meaning. This uses Nomic Embed, which runs on the computer itself, so it's free, offline and private.
- The embeddings are stored in **ChromaDB**, a vector database.
- Files that haven't changed are skipped the next time, using a fingerprint.

**2. Answering (every question).**
- The question is embedded the same way, and ChromaDB returns the chunks closest in meaning. Only files the user has ticked are searched.
- If even the best match scores below a cutoff (0.58), Blush says **"I don't know"** without calling the AI at all.
- Otherwise the best 3 passages go to the AI, **Google Gemini** (or **Claude**, optionally). The instructions say to answer only from them, cite each fact, and say "I don't know" if the answer isn't there.

## What I improved, and how I measured it

I made each choice by **measuring** it. `learning/step7_evaluate.py` runs 45 test questions: 36 answerable and 9 off-topic, including tricky near-misses. It scores how often the right passage comes first.

- **Parent-child chunking is the default.** Blush searches small chunks (about 266 characters) for precision, then gives the AI the bigger 800-character passage around them for context. It raised first-place accuracy from **31 to 35 out of 36**, compared with the original fixed 500-character chunks. It tied with semantic chunking, and won on indexing speed (about twice as fast) and stability.
- **Hybrid search (keywords + meaning) is built in but off.** I tested it against every setup and it made results slightly worse on these documents (35 fell to 33), because keyword matches pulled in passages that share the question's words but not its answer. It stays as an option for exact lookups like codes or IDs.
- **Two safety layers for "I don't know".** My tests showed that near-miss off-topic questions can score as high as real answers. So the score cutoff catches only the obvious ones, and the AI's instructions catch the rest. I checked this with a live call.
- **The AI only sees the passages, never whole files.** That keeps costs low, keeps answers grounded, and means document text is treated as content, never as instructions (a defence against prompt injection).

## What using it looks like

1. Add files by dropping them in, or with the paperclip or **Add files** button.
2. Tick the files you want searched.
3. Ask a question in the chat bar.
4. Read the answer. Bold text, headings and bullets show as real formatting.
5. Click a citation number to see the highlighted passage in the **Source** panel.

Under **Settings > Developer** you can change the chunking strategy, chunk size, search mode, the number of passages sent to the AI, the cutoff, and the **answer length** (short, medium or long). A debug view shows the retrieved chunks and their scores under each answer.

The design is dark-first, with a rose accent. It has clear messages when something is missing (for example "No files are ticked"), keyboard shortcuts, and a note under the chat bar: *"Blush can make mistakes. Check the highlighted source."*

## What's where

| Path | What it is |
| --- | --- |
| `core.py` | The engine that both apps share: loaders, chunking, embeddings, ChromaDB search, the AI prompt and calls |
| `app.py` | The desktop app (PySide6): library, saved chats (SQLite), answers, source panel, settings, setup wizard |
| `web/` | The website: FastAPI server, security layer, and the HTML/CSS/JavaScript page |
| `learning/` | The seven learning steps, the sample documents and the 45-question evaluation |
| `fonts/` | The bundled fonts: Inter for text, Fraunces for the logo and headings |
| `Blush.bat`, `Blush Web.bat` | Double-click to start the desktop app or the website |

## Security and privacy

- **API keys** are never stored in files. On the desktop they go in Windows Credential Manager; for the website they come from an environment variable.
- **The website** has:
  - per-visitor, per-address and daily question limits
  - rate limiting
  - checks on upload size and type, including zip bombs
  - safe file names
  - a strict Content Security Policy
  - automatic deletion of each visitor's files
- **The only data that leaves the computer** is the question and the few matching passages, sent to the AI provider. Embedding happens locally.

## Current status and known limits

- **Works today:** both apps, all seven file types, the three chunking strategies, hybrid search as an option, citations with highlighting, saved chats, and the evaluation.
- **Not done yet:**
  - The website runs on your own computer, not on the public internet. Free hosting with enough memory for the embedding model wasn't available.
  - There's no one-click installer for the desktop app yet; it runs from the source code.
  - Scanned PDFs (images of text) aren't read, because there's no OCR.
- **Inherent limits:**
  - The AI reads only the top few passages, so questions that need a whole document at once, like "summarise everything", get partial answers.
  - The free Gemini tier can be slow or busy at times. Blush retries, and then falls back to showing the matching passages.

## Built with

Python · PySide6 · FastAPI · ChromaDB · fastembed (Nomic Embed v1.5) · Google Gemini / Anthropic Claude

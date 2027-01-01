"""
Step 7: Evaluation. Measure how well retrieval works, instead of checking by eye.

eval_questions.json holds questions with known answers (which file, and a phrase
the right chunk must contain) plus questions the documents don't cover.

For every chunk size, we index the documents into a temporary ChromaDB collection
(in memory, so your real blush_db/ is not touched) and ask every question.

Measures (all retrieval, no LLM, so it is free and fast):
    Hit rate @k   share of answerable questions whose right chunk is in the top k.
    MRR           mean reciprocal rank: right chunk 1st = 1, 2nd = 0.5, 3rd = 0.33,
                  missing = 0. Rewards putting the right chunk near the top.
    Cutoff check  with MIN_SCORE: answerable questions wrongly blocked, and
                  unanswerable questions correctly blocked ("I don't know").

Run it:
    .venv\\Scripts\\python learning\\step7_evaluate.py
"""

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))   # so these scripts can use ../core.py

import json
import time
from pathlib import Path

import chromadb
from fastembed import TextEmbedding

import core as store
from step2_embeddings import MODEL_NAME
from step4_answer import MIN_SCORE

HERE = Path(__file__).parent
DOCUMENTS = HERE / "documents"
CHUNK_SETTINGS = [(200, 20), (300, 30), (500, 50), (800, 80)]   # (size, overlap)
K_VALUES = [1, 3, 5]
CUTOFFS = [0.50, 0.55, 0.58, 0.60, 0.65]


def is_right(hit, q):
    return hit["source"] == q["source"] and q["must_contain"] in hit["text"]


def run_questions(collection, questions, q_vectors, n, mode="vector"):
    """For each question, the top n hits as {score, text, source}. Uses the app's own
    search, so parent-child results are scored on the parent passage the AI would read.
    mode "hybrid" adds keyword (BM25) ranking, merged by reciprocal rank fusion."""
    if mode == "hybrid":
        return [store.search_hybrid(collection, vec, q["question"], n) for q, vec in zip(questions, q_vectors)]
    return [store.search_vector(collection, vec, n) for vec in q_vectors]


def best_score(hits, k=3):
    """The score the cutoff looks at: the best cosine score among the passages the AI would get."""
    return max(h["score"] for h in hits[:k])


def score(questions, results):
    """hit@k for each k, and MRR, over the answerable questions."""
    ranks = [rank_of_right(res, q) for q, res in zip(questions, results) if q["source"]]
    hits = [sum(1 for r in ranks if r and r <= k) for k in K_VALUES]
    return ranks, hits, sum(1 / r for r in ranks if r) / len(ranks)


def rank_of_right(hits, q):
    """1-based rank of the first right chunk, or None if it's not there."""
    return next((i for i, h in enumerate(hits, start=1) if is_right(h, q)), None)


def main() -> None:
    data = json.loads((HERE / "eval_questions.json").read_text(encoding="utf-8"))
    questions = data["questions"]
    answerable = [q for q in questions if q["source"]]
    unanswerable = [q for q in questions if not q["source"]]
    print(f"{len(answerable)} answerable + {len(unanswerable)} unanswerable questions.")

    print(f"Loading {MODEL_NAME}...")
    embedder = TextEmbedding(MODEL_NAME)
    # The questions don't change between settings, so embed them once.
    q_vectors = [v.tolist() for v in embedder.embed([f"search_query: {q['question']}" for q in questions])]
    client = chromadb.EphemeralClient()          # in memory, thrown away at the end

    max_k = max(K_VALUES)
    all_results = {}
    print("\n=== Retrieval by chunk size and top k ===")
    print(f"{'chunk size':>12} {'chunks':>7} " + " ".join(f"{'hit@'+str(k):>7}" for k in K_VALUES) + f" {'MRR':>6}")
    for size, overlap in CHUNK_SETTINGS:
        col = client.get_or_create_collection(f"eval_{size}", metadata={"hnsw:space": "cosine"},
                                              embedding_function=None)
        store.index_folder(col, DOCUMENTS, embedder, size, overlap)
        results = run_questions(col, questions, q_vectors, max_k)
        all_results[size] = results

        ranks, hits, mrr = score(questions, results)
        print(f"{size:>8}/{overlap:<3} {col.count():>7} "
              + " ".join(f"{h:>4}/{len(ranks):<2}" for h in hits) + f" {mrr:>6.2f}")

    # ---- Chunking strategies, reported separately for short files and the long transcript ----
    groups = {"all": lambda q: True, "short": lambda q: q.get("group") == "short",
              "long": lambda q: q.get("group") == "long"}
    print("\n=== Chunking strategy (500/50), by document type ===")
    print(f"{'strategy':>13} {'group':>6} {'chunks':>7} {'index s':>8} " + " ".join(f"{'hit@'+str(k):>7}" for k in K_VALUES)
          + f" {'MRR':>6} {'off-topic blocked':>18}")
    for strategy in store.STRATEGIES:
        col = client.get_or_create_collection(f"eval_{strategy}", metadata={"hnsw:space": "cosine"},
                                              embedding_function=None)
        t0 = time.time()
        store.index_folder(col, DOCUMENTS, embedder, 500, 50, strategy)
        seconds = time.time() - t0
        results = run_questions(col, questions, q_vectors, max_k)
        for name, keep in groups.items():
            qs = [(q, r) for q, r in zip(questions, results) if keep(q)]
            ranks, hits, mrr = score([q for q, _ in qs], [r for _, r in qs])
            off = [r for q, r in qs if not q["source"]]
            blocked = sum(1 for r in off if best_score(r) < MIN_SCORE)
            print(f"{strategy if name == 'all' else '':>13} {name:>6} {col.count() if name == 'all' else '':>7} "
                  f"{f'{seconds:.1f}' if name == 'all' else '':>8} "
                  + " ".join(f"{h:>4}/{len(ranks):<2}" for h in hits) + f" {mrr:>6.2f} {blocked:>12}/{len(off)}")

    # ---- The long transcript only: does a different chunk size change the winner? ----
    long_qs = [q for q in questions if q.get("group") == "long"]
    long_vecs = [v for q, v in zip(questions, q_vectors) if q.get("group") == "long"]
    print("\n=== Long transcript only: strategy x chunk size (hit@1 / hit@3 / MRR) ===")
    sizes = [(300, 30), (500, 50), (800, 80)]
    print(f"{'strategy':>13} " + " ".join(f"{f'{s}/{o}':>20}" for s, o in sizes))
    for strategy in store.STRATEGIES:
        cells = []
        for size, overlap in sizes:
            col = client.get_or_create_collection(f"long_{strategy}_{size}", metadata={"hnsw:space": "cosine"},
                                                  embedding_function=None)
            store.index_folder(col, DOCUMENTS, embedder, size, overlap, strategy)
            ranks, hits, mrr = score(long_qs, run_questions(col, long_qs, long_vecs, max_k))
            cells.append(f"{hits[0]:>2}/{len(ranks)} {hits[1]:>2}/{len(ranks)} {mrr:.2f}")
        print(f"{strategy:>13} " + " ".join(f"{c:>20}" for c in cells))

    # ---- Did hybrid search change which chunking is best? Every strategy x size x search mode ----
    print("\n=== All 45 questions: strategy x chunk size x search mode ===")
    print(f"{'strategy':>13} {'size':>8} {'mode':>7} {'hit@1':>6} {'hit@3':>6} {'MRR':>5} "
          f"{'long hit@1':>10} {'short hit@1':>11} {'off-topic blocked':>18} {'search ms':>9}")
    long_mask = [q.get("group") == "long" for q in questions]
    grid = [(s, 300, 30) for s in store.STRATEGIES] + [(s, 500, 50) for s in store.STRATEGIES] \
        + [(s, 800, 80) for s in store.STRATEGIES] + [("fixed", 1000, 100)]
    for strategy, size, overlap in grid:
        col = client.get_or_create_collection(f"grid_{strategy}_{size}", metadata={"hnsw:space": "cosine"},
                                              embedding_function=None)
        store.index_folder(col, DOCUMENTS, embedder, size, overlap, strategy)
        for mode in store.SEARCH_MODES:
            t0 = time.time()
            results = run_questions(col, questions, q_vectors, max_k, mode)
            ms = (time.time() - t0) * 1000 / len(questions)
            ranks, hits, mrr = score(questions, results)
            long_r = [rank_of_right(r, q) for q, r, lg in zip(questions, results, long_mask) if q["source"] and lg]
            short_r = [rank_of_right(r, q) for q, r, lg in zip(questions, results, long_mask) if q["source"] and not lg]
            off = [r for q, r in zip(questions, results) if not q["source"]]
            blocked = sum(1 for r in off if best_score(r) < MIN_SCORE)
            print(f"{strategy:>13} {f'{size}/{overlap}':>8} {mode:>7} {hits[0]:>3}/{len(ranks)} {hits[1]:>3}/{len(ranks)} "
                  f"{mrr:>5.2f} {sum(1 for r in long_r if r == 1):>7}/{len(long_r)} "
                  f"{sum(1 for r in short_r if r == 1):>8}/{len(short_r)} {blocked:>14}/{len(off)} {ms:>9.1f}")

    # ---- Cutoff: uses the best score only, so it doesn't depend on k ----
    default = all_results[500]
    print(f"\n=== Score cutoff (chunk size 500) ===")
    print(f"{'cutoff':>7} {'real questions wrongly blocked':>32} {'off-topic correctly blocked':>29}")
    for cut in CUTOFFS:
        wrong = sum(1 for q, r in zip(questions, default) if q["source"] and r[0]["score"] < cut)
        right = sum(1 for q, r in zip(questions, default) if not q["source"] and r[0]["score"] < cut)
        mark = "  <- current MIN_SCORE" if cut == MIN_SCORE else ""
        print(f"{cut:>7.2f} {wrong:>26}/{len(answerable):<5} {right:>23}/{len(unanswerable):<5}{mark}")

    # ---- Detail for the current settings: where does it go wrong? ----
    print(f"\n=== Each question (chunk size 500, top k 3, cutoff {MIN_SCORE}) ===")
    for q, res in zip(questions, default):
        best = res[0]["score"]
        if q["source"]:
            rank = rank_of_right(res, q)
            ok = rank is not None and rank <= 3 and best >= MIN_SCORE
            why = (f"right chunk ranked {rank}" if rank else "right chunk not in top 5")
            if best < MIN_SCORE:
                why += ", but blocked by the cutoff"
        else:
            ok = best < MIN_SCORE
            why = "blocked (I don't know)" if ok else f"NOT blocked, top hit {res[0]['source']}"
        print(f"  {'OK  ' if ok else 'MISS'} {best:.3f}  {q['question']}  ({why})")


if __name__ == "__main__":
    main()

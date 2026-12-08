# Gold-standard evaluation

Phase 4 asks for a small gold-standard set (5–10 questions against known documents), a
retrieval precision figure, and confirmation that answers cite only retrieved passages.
This package is that set plus the script that measures it.

## What is in it

- `gold_set.json`: three short documents about invented studies (a PDF on perovskite tandem
  cells, a DOCX on urban heat islands, a PDF on pollinator decline) and nine questions.
  The studies are invented so a model cannot answer from memory: a correct answer has to
  come from retrieval. Each question names the document and an exact **evidence phrase**; a
  retrieved passage counts as relevant only if it contains that phrase.
- `fixtures.py`: builds real PDF and DOCX files from the JSON, so the text, questions and
  evidence cannot drift apart. Unit tests parse them with the application's own parsers.
- `metrics.py`: precision@k, hit rate@k, MRR, keyword recall and citation validity, as pure
  functions with unit tests (`tests/unit/test_evaluation.py`).
- `run_eval.py`: runs the real application in-process, uploads the documents, asks every
  question over HTTP and prints a report.

## Running it

From `backend/`, with the development dependencies installed and Postgres reachable:

```
python -m evaluation.run_eval                      # retrieval only, no LLM spend
python -m evaluation.run_eval --rerank             # with the cross-encoder reranker
python -m evaluation.run_eval --llm live           # also answers, with the configured LLM
python -m evaluation.run_eval --output results/run.json
```

It creates a throwaway `aegis_eval` database and drops it afterwards, so development data
is not touched. Embeddings use the real model, so the retrieval numbers are those of the
real pipeline. In Docker, copy this folder next to `app` and run it inside the backend
container, since that is where the model and database are reachable.

`--llm fake` (the default) answers with a stub that cites the top source. It runs the whole
query path, citation checks included, but says nothing about answer quality, so keyword
recall is reported only with `--llm live`.

## What the numbers mean

- **Chunk precision@5**: share of the top five passages that contain the evidence phrase.
  Each question has one evidence sentence, which sits in one passage (two when chunks
  overlap), so this is capped near 0.2 by construction. Read it next to the other figures.
- **Document precision@5**: share of the top five passages from the right document.
- **Hit rate@5**: share of questions whose evidence is in the top five.
- **MRR**: mean of 1 / rank of the first passage that contains the evidence.
- **Citation validity**: of the `[Doc N, ...]` markers in an answer, the share that point at
  a retrieved passage. Answers with no citation are excluded and reported separately.

## Results

Chunk size is 250 tokens with 40 overlap, not the production 700, because the gold documents
are short; at 700 tokens each would be one chunk and there would be nothing to rank.

| Run | Hit rate@5 | MRR | Doc precision@5 | Chunk precision@5 |
|---|---|---|---|---|
| Hybrid search (RRF), no reranker | 0.889 | 0.852 | 0.489 | 0.178 |
| Hybrid search plus cross-encoder reranker | 0.889 | 0.905 | 0.511 | 0.178 |

Snapshots are in `results/`. Citation validity was 1.0 and no answer carried a citation
warning, but with the stub LLM that only shows the citation plumbing works.

One question, `heat-green-roofs`, misses the top five in both runs: its wording matches the
Methods paragraph about green-roof plots more closely than the Results sentence holding the
number. The reranker does not fix it.

## Not measured

Answer quality, keyword recall, latency and cost per query need `--llm live`. At the time of
writing the configured OpenAI account had no credit (HTTP 429 `insufficient_quota`), so
those figures have not been produced. The latency in the table above is retrieval only;
the reranker's first query includes about 37 seconds of one-off model loading.

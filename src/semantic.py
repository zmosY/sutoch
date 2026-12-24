"""Local E5 inference for the small teaching catalog. No network at runtime."""
import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

ENABLED = os.getenv("SEMANTIC_SEARCH", "1") != "0"
MODEL = Path(__file__).resolve().parent.parent
worker = Lock()


@lru_cache(maxsize=1)
def encoder():
    import numpy as np
    import onnxruntime as ort
    import sentencepiece as sp

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.add_session_config_entry("session.disable_prepacking", "1")
    options.enable_mem_pattern = False
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    session = ort.InferenceSession(str(MODEL / "model.onnx"), options, providers=["CPUExecutionProvider"])
    tokenizer = sp.SentencePieceProcessor(model_file=str(MODEL / "tokenizer.model"))

    def encode(text):
        # XLM-R reserves 0,1,2,3 for BOS, PAD, EOS, UNK. SentencePiece UNK is 0.
        pieces = tokenizer.encode(text)[:126]
        ids = np.array([[0, *(i + 1 if i else 3 for i in pieces), 2]], dtype=np.int64)
        states = session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids),
                                    "token_type_ids": np.zeros_like(ids)})[0]
        vector = states[0].mean(axis=0)
        if vector.shape != (384,) or not np.isfinite(vector).all() or not np.linalg.norm(vector):
            raise RuntimeError("Unexpected E5 output")
        # Existing course DB uses vector(1536). Zero padding preserves cosine distance.
        return "[" + ",".join(map(str, vector.tolist())) + ",0" * 1152 + "]"

    return encode


def rank(cur, query, rows):
    """Return up to three available properties, or None to request lexical fallback."""
    if not ENABLED or not worker.acquire(timeout=4):
        return None
    try:
        if not rows:
            return []
        by_id = {p["id"]: p for p in rows}
        ids = list(by_id)
        cur.execute("SELECT property_id, document_text FROM property_embeddings WHERE property_id=ANY(%s)", (ids,))
        cached = {r["property_id"]: r["document_text"] for r in cur.fetchall()}
        try:
            encode = encoder()
            needle = encode("query: " + query)
            for pid, p in by_id.items():
                text = ". ".join([p["title"], p["address"], ", ".join(p["amenities"]), p["description"] or ""])
                stamp = "e5-small-int8-v1: " + text
                if cached.get(pid) == stamp:
                    continue
                embedding = encode("passage: " + text)
                cur.execute("""
                    INSERT INTO property_embeddings(property_id, embedding, document_text)
                    SELECT id, %s::vector, %s FROM properties WHERE id=%s
                    ON CONFLICT(property_id) DO UPDATE SET embedding=excluded.embedding,
                        document_text=excluded.document_text, created_at=now()
                """, (embedding, stamp, pid))
        except Exception as exc:
            if not isinstance(exc, (ImportError, OSError, RuntimeError, ValueError)) and not (
                type(exc).__module__.startswith("onnxruntime")
            ):
                raise
            logging.exception("E5 unavailable, using text search")
            return None
        cur.execute("""
            SELECT property_id FROM property_embeddings WHERE property_id=ANY(%s)
            ORDER BY embedding <=> %s::vector, property_id LIMIT 3
        """, (ids, needle))
        return [by_id[r["property_id"]] for r in cur.fetchall()]
    finally:
        worker.release()

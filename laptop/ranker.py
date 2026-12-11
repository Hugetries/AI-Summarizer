# ==============================================================================
#  ranker.py – the machine-learning part of the summary
#
#  1. EMBEDDINGS: turns every sentence into 384 numbers that capture its MEANING
#     (model: all-MiniLM-L6-v2). "The CPU runs code" and "the processor executes
#     programs" share no words, but their numbers are close. Used to find topics
#     and to see which sentences sit at the heart of the lecture.
#     Runs offline with onnxruntime + tokenizers, which faster-whisper already
#     installs. Downloaded once (~90 MB), like the Whisper model.
#
#  2. CLASSIFIER: a logistic-regression model, trained by train.py on YOUR
#     highlights (stars) and "not useful" clicks, that predicts how likely you
#     are to want each sentence in your notes. Saved as plain numbers in
#     ranker.json, so the app needs no extra library to use it.
#
#  No trained model yet (or embeddings unavailable)? The summary falls back to
#  TextRank + rules, exactly as before.
# ==============================================================================

import json
import threading
from pathlib import Path

import numpy as np

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_FILE = Path(__file__).parent / "ranker.json"

# The numbers describing each sentence, in this exact order (train.py uses the same list)
FEATURES = [
    "textrank",           # TextRank score (1.0 = average for this lecture)
    "tfidf_mean",         # how rare/special its words are on average
    "position",           # 0 = start of lecture, 1 = end
    "length",             # log of the number of useful words
    "admin_words",        # login, deadline, attendance... (capped at 3)
    "definition",         # "X is defined as Y", "X is a ..."
    "important",          # lecturer said "important"/"exam" about it
    "keyword_overlap",    # share of its words that are lecture keywords
    "embed_centrality",   # meaning: how close to the lecture's overall meaning
    "embed_textrank",     # meaning: TextRank run on embeddings instead of words
]

_lock = threading.Lock()
_embedder = None          # (tokenizer, onnx session) once loaded
_embed_failed = False     # don't retry a failed download on every lecture
_model_cache = {"mtime": None, "model": None}


def _load_embedder():
    global _embedder, _embed_failed
    with _lock:                          # two lectures summarised at once: load only once
        if _embedder is None and not _embed_failed:
            try:
                import onnxruntime
                from huggingface_hub import hf_hub_download
                from tokenizers import Tokenizer

                def fetch(name):   # cached copy first: no internet call on every start
                    try:
                        return hf_hub_download(EMBED_MODEL, name, local_files_only=True)
                    except Exception:
                        return hf_hub_download(EMBED_MODEL, name)
                tokenizer = Tokenizer.from_file(fetch("tokenizer.json"))
                tokenizer.enable_truncation(max_length=256)
                tokenizer.enable_padding()
                session = onnxruntime.InferenceSession(fetch("onnx/model.onnx"),
                                                       providers=["CPUExecutionProvider"])
                _embedder = (tokenizer, session)
            except Exception as error:   # offline on first run, missing package...: keep working without
                _embed_failed = True
                print(f"Sentence embeddings are off ({error}). Using word overlap instead.")
    return _embedder


def embed(texts):
    """Sentence vectors, one row per text, each of length 1. None if unavailable."""
    if not texts:
        return None
    loaded = _load_embedder()
    if loaded is None:
        return None
    tokenizer, session = loaded
    wants_types = "token_type_ids" in {i.name for i in session.get_inputs()}
    rows = []
    for start in range(0, len(texts), 64):
        batch = tokenizer.encode_batch(list(texts[start:start + 64]))
        ids = np.array([b.ids for b in batch], dtype=np.int64)
        mask = np.array([b.attention_mask for b in batch], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if wants_types:
            feeds["token_type_ids"] = np.zeros_like(ids)
        hidden = session.run(None, feeds)[0]                 # (batch, tokens, 384)
        m = mask[..., None]
        rows.append((hidden * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1))   # mean of real tokens
    vectors = np.vstack(rows)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


def load_model():
    """The trained classifier from ranker.json, re-read only when train.py saves a new one."""
    try:
        mtime = MODEL_FILE.stat().st_mtime
    except FileNotFoundError:
        return None
    if _model_cache["mtime"] != mtime:
        try:
            model = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
            if model.get("features") != FEATURES:
                print("ranker.json was trained for a different version – run train.py again.")
                model = None
        except (OSError, ValueError) as error:
            print(f"Couldn't read ranker.json ({error}) – using TextRank.")
            model = None
        _model_cache.update(mtime=mtime, model=model)
    return _model_cache["model"]


def model_id(model):
    """Changes whenever a new model is trained, so old summaries get remade with it."""
    return model.get("trained") if model else None


def predict(model, X):
    """Probability (0 to 1) that you'd want each sentence in your notes."""
    z = ((X - np.array(model["mean"])) / np.array(model["scale"])) @ np.array(model["coef"]) + model["intercept"]
    return 1 / (1 + np.exp(-z))

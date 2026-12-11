# ==============================================================================
#  train.py – teach the summary what YOU find important
#
#  Learns from your lectures:
#     ☆ starred sentences ("My highlights")   -> sentences you want
#     ✕ "not useful" on a summary point        -> sentences you don't want
#     everything else in a lecture you marked  -> probably not wanted (counts less)
#
#  Then checks itself honestly: it trains on some lectures and tests on others
#  it has never seen, and compares against the old TextRank summary.
#  Only if there is enough data does it save ranker.json, which the app picks
#  up automatically (your summaries are remade with it the next time the app starts).
#
#  Run:   pip install scikit-learn      (only needed for training)
#         python train.py
# ==============================================================================

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

import lecture_summarizer as summarizer
import ranker

LECTURE_FOLDER = Path(__file__).parent / "lectures"   # same folder app.py uses
UNMARKED_WEIGHT = 0.3     # unmarked sentences are only "probably not wanted"
MIN_LECTURES = 3
MIN_POSITIVES = 15
TIME_WINDOW = 300         # a star only matches sentences within 5 minutes of it


def matching_sentences(analysis, items):
    """Sentence positions that a starred / not-useful item refers to.

    The item may be a transcript line (part of a sentence) or a cleaned-up
    summary point (one or two sentences), so match on shared words and time.
    """
    found = set()
    for t, text in items:
        words = set(summarizer.get_words(text))
        if not words:
            continue
        for i, (start, _) in enumerate(analysis["sentences"]):
            sentence = set(analysis["sentence_words"][i])
            if sentence and abs(start - t) <= TIME_WINDOW \
                    and len(words & sentence) / min(len(words), len(sentence)) >= 0.7:
                found.add(i)
    return found


def load_examples(folder):
    """One entry per lecture you've marked: features, labels, weights, baseline scores."""
    examples = []
    for info_file in sorted(Path(folder).glob("*/info.json")):
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        liked, disliked = info.get("starred") or [], info.get("not_useful") or []
        if not info.get("transcript") or not (liked or disliked):
            continue
        analysis = summarizer.analyse([(t, text) for t, text in info["transcript"]])
        if analysis is None:
            continue
        count = len(analysis["sentences"])
        y = np.zeros(count)
        w = np.full(count, UNMARKED_WEIGHT)
        for i in matching_sentences(analysis, disliked):
            w[i] = 1.0
        for i in matching_sentences(analysis, liked):      # a star wins over "not useful"
            y[i], w[i] = 1, 1.0
        examples.append({"title": info.get("title", info_file.parent.name), "X": analysis["features"],
                         "y": y, "w": w, "baseline": analysis["rule_scores"],
                         "embedded": analysis["embeddings"] is not None})
    return examples


def precision_at(scores, y, k):
    top = np.argsort(scores)[::-1][:k]
    return float(y[top].mean()) if len(top) else 0.0


def evaluate(examples, make_model):
    """Leave-lectures-out test: is the model better than TextRank on UNSEEN lectures?"""
    from sklearn.metrics import average_precision_score
    from sklearn.model_selection import GroupKFold

    X = np.vstack([e["X"] for e in examples])
    y = np.concatenate([e["y"] for e in examples])
    w = np.concatenate([e["w"] for e in examples])
    groups = np.concatenate([[n] * len(e["y"]) for n, e in enumerate(examples)])
    results = {"model_ap": [], "textrank_ap": [], "model_p10": [], "textrank_p10": []}
    for train_rows, test_rows in GroupKFold(n_splits=min(5, len(examples))).split(X, y, groups):
        if y[train_rows].sum() == 0:
            continue
        model = make_model().fit(X[train_rows], y[train_rows], logisticregression__sample_weight=w[train_rows])
        for n in np.unique(groups[test_rows]):
            e = examples[n]
            if e["y"].sum() == 0:
                continue                           # nothing starred: no way to score it
            predicted = model.predict_proba(e["X"])[:, 1]
            results["model_ap"].append(average_precision_score(e["y"], predicted))
            results["textrank_ap"].append(average_precision_score(e["y"], e["baseline"]))
            results["model_p10"].append(precision_at(predicted, e["y"], 10))
            results["textrank_p10"].append(precision_at(e["baseline"], e["y"], 10))
    return {k: float(np.mean(v)) if v else None for k, v in results.items()}


def make_model():
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    # Logistic regression: simple, fast, and every weight can be read and explained.
    return make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=2000))


def main():
    p = argparse.ArgumentParser(description="Train the summary on your highlights.")
    p.add_argument("--lectures", default=str(LECTURE_FOLDER))
    p.add_argument("--out", default=str(ranker.MODEL_FILE))
    args = p.parse_args()
    try:
        import sklearn  # noqa: F401
    except ImportError:
        sys.exit("Training needs scikit-learn:  pip install scikit-learn")

    print("Reading your lectures (the first run downloads the sentence-meaning model)...")
    examples = load_examples(args.lectures)
    positives = int(sum(e["y"].sum() for e in examples))
    print(f"Found {len(examples)} marked lectures with {positives} highlighted sentences.")
    if len(examples) < MIN_LECTURES or positives < MIN_POSITIVES:
        sys.exit(f"Not enough yet: star important sentences in at least {MIN_LECTURES} lectures "
                 f"({MIN_POSITIVES}+ stars in total), then run this again. Nothing was changed.")

    scores = evaluate(examples, make_model)
    print("\nTested on lectures the model never saw while learning:")
    print(f"  {'':24}{'TextRank (old)':>16}{'Trained model':>16}")
    print(f"  {'Average precision':24}{scores['textrank_ap']:>16.3f}{scores['model_ap']:>16.3f}")
    print(f"  {'Top-10 precision':24}{scores['textrank_p10']:>16.3f}{scores['model_p10']:>16.3f}")
    print("  (1.0 = every top sentence is one you starred)")

    X = np.vstack([e["X"] for e in examples])
    y = np.concatenate([e["y"] for e in examples])
    w = np.concatenate([e["w"] for e in examples])
    model = make_model().fit(X, y, logisticregression__sample_weight=w)
    scaler, logistic = model.named_steps["standardscaler"], model.named_steps["logisticregression"]
    saved = {
        "features": ranker.FEATURES,
        "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "coef": logistic.coef_[0].tolist(), "intercept": float(logistic.intercept_[0]),
        "uses_embeddings": all(e["embedded"] for e in examples),
        "trained": datetime.now().isoformat(timespec="seconds"),
        "lectures": len(examples), "positives": positives, "test_scores": scores,
    }

    print("\nWhat it learned (positive = makes a sentence more likely to be kept):")
    for name, weight in sorted(zip(ranker.FEATURES, saved["coef"]), key=lambda x: -abs(x[1])):
        print(f"  {name:18} {weight:+.2f}")

    if scores["model_ap"] is not None and scores["model_ap"] < scores["textrank_ap"]:
        print("\nThe trained model is NOT better than TextRank yet, so it was not saved.")
        print("Star more sentences (especially in different subjects) and try again.")
        return
    Path(args.out).write_text(json.dumps(saved, indent=2), encoding="utf-8")
    print(f"\nSaved {args.out}. Restart the app: your summaries are remade with it automatically.")


if __name__ == "__main__":
    main()

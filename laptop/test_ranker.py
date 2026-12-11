"""Tests for the machine-learning summary. Run: python -m unittest test_ranker -v

No downloads needed: the embedding model is replaced by a small fake one.
"""
import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import lecture_summarizer as summarizer
import ranker
import train

NET = ["A router is a device that forwards packets between networks.",
       "The TCP protocol makes sure every packet arrives in order.",
       "An IP address is defined as a unique number for each device on the network.",
       "Switches work inside one local network and learn MAC addresses.",
       "Packets that get lost are sent again by TCP after a timeout.",
       "UDP is faster than TCP because it does not check delivery."]
DB = ["A database is an organised collection of data stored on a computer.",
      "Normalization removes duplicate data by splitting tables.",
      "A primary key is defined as a column that identifies each row.",
      "SQL queries use SELECT to read rows from a table.",
      "Foreign keys link one table to another table.",
      "Indexes make queries faster but slow down inserts."]
ADMIN = ["Please log in to Microsoft Teams and mark your attendance.",
         "The submission deadline for the tutorial is on Friday."]


def lecture(seed, n=120):
    rng = random.Random(seed)
    out, t = [], 0.0
    for i in range(n):
        pool = NET if i < n // 2 else DB
        out.append((t, rng.choice(ADMIN) if rng.random() < 0.1 else rng.choice(pool)))
        t += rng.uniform(4, 12)
    return out


def fake_embed(texts):
    """Stand-in for MiniLM: networking and database sentences point different ways."""
    rows = []
    for text in texts:
        v = np.array([1.0 if text in NET else 0.1, 1.0 if text in DB else 0.1, 1.0 if text in ADMIN else 0.1,
                      (hash(text) % 7) / 70])
        rows.append(v / np.linalg.norm(v))
    return np.array(rows)


class Analyse(unittest.TestCase):
    def test_features_shape_and_fallback(self):
        with mock.patch.object(ranker, "embed", return_value=None):
            a = summarizer.analyse(lecture(1))
        self.assertEqual(a["features"].shape, (len(a["sentences"]), len(ranker.FEATURES)))
        self.assertTrue(np.isfinite(a["features"]).all())
        self.assertTrue((a["features"][:, ranker.FEATURES.index("embed_centrality")] == 0).all())
        self.assertIsNone(summarizer.analyse([]))

    def test_embeddings_fill_meaning_features(self):
        with mock.patch.object(ranker, "embed", side_effect=fake_embed):
            a = summarizer.analyse(lecture(1))
        col = a["features"][:, ranker.FEATURES.index("embed_centrality")]
        self.assertGreater(col.std(), 0)

    def test_no_model_means_old_textrank_result(self):
        with mock.patch.object(ranker, "embed", return_value=None), \
                mock.patch.object(ranker, "load_model", return_value=None):
            result = summarizer.summarize(lecture(2))
        self.assertIsNone(result["ranker"])
        self.assertTrue(result["summary"])


class Matching(unittest.TestCase):
    def test_star_on_line_and_on_cleaned_summary_point(self):
        with mock.patch.object(ranker, "embed", return_value=None):
            a = summarizer.analyse([(0, "Okay so the router forwards packets"), (5, "between networks."),
                                    (12, "Normalization removes duplicate data."), (20, "SQL reads rows.")])
        router = next(i for i, (_, s) in enumerate(a["sentences"]) if "router" in s.lower())
        self.assertEqual(train.matching_sentences(a, [[0, "the router forwards packets"]]), {router})
        self.assertEqual(train.matching_sentences(a, [[0, "The router forwards packets between networks."]]), {router})
        self.assertEqual(train.matching_sentences(a, [[2000, "The router forwards packets between networks."]]), set())


class Training(unittest.TestCase):
    def make_folder(self, root, lectures=4):
        """Lectures where 'you' starred the definition sentences and hid the admin ones."""
        for n in range(lectures):
            pieces = lecture(10 + n)
            info = {"id": f"l{n}", "title": f"Lecture {n}", "status": "done",
                    "transcript": [[t, s] for t, s in pieces],
                    "starred": [[t, s] for t, s in pieces if "defined as" in s or " is a" in s],
                    "not_useful": [[t, s] for t, s in pieces if s in ADMIN][:3]}
            folder = Path(root) / info["id"]
            folder.mkdir()
            (folder / "info.json").write_text(json.dumps(info), encoding="utf-8")

    def test_train_save_and_use(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(ranker, "embed", side_effect=fake_embed):
            self.make_folder(root)
            out = Path(root) / "ranker.json"
            with mock.patch("sys.argv", ["train.py", "--lectures", root, "--out", str(out)]), \
                    contextlib.redirect_stdout(io.StringIO()) as printed:
                train.main()
            self.assertIn("Tested on lectures the model never saw", printed.getvalue())
            self.assertTrue(out.exists(), printed.getvalue())
            model = json.loads(out.read_text())
            self.assertEqual(model["features"], ranker.FEATURES)
            self.assertTrue(model["uses_embeddings"])

            # The exported numbers must give the same answer as scikit-learn itself
            examples = train.load_examples(root)
            X = np.vstack([e["X"] for e in examples])
            y = np.concatenate([e["y"] for e in examples])
            w = np.concatenate([e["w"] for e in examples])
            sk = train.make_model().fit(X, y, logisticregression__sample_weight=w)
            np.testing.assert_allclose(ranker.predict(model, X), sk.predict_proba(X)[:, 1], atol=1e-6)

            # summarize() now picks what you starred, and says which model did it
            with mock.patch.object(ranker, "load_model", return_value=model):
                result = summarizer.summarize(lecture(99))
            self.assertEqual(result["ranker"], model["trained"])
            hits = sum(("defined as" in s or " is a" in s) for _, s in result["summary"])
            self.assertGreaterEqual(hits / len(result["summary"]), 0.5)
            self.assertEqual(len({s for _, s in result["summary"]}), len(result["summary"]), "repeated point")

    def test_model_needing_embeddings_falls_back_without_them(self):
        model = {"features": ranker.FEATURES, "uses_embeddings": True, "trained": "x",
                 "mean": [0] * 10, "scale": [1] * 10, "coef": [0] * 10, "intercept": 0}
        with mock.patch.object(ranker, "embed", return_value=None), \
                mock.patch.object(ranker, "load_model", return_value=model):
            self.assertIsNone(summarizer.summarize(lecture(3))["ranker"])

    def test_too_little_data_saves_nothing(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(ranker, "embed", return_value=None):
            self.make_folder(root, lectures=1)
            out = Path(root) / "ranker.json"
            with mock.patch("sys.argv", ["train.py", "--lectures", root, "--out", str(out)]), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                train.main()
            self.assertFalse(out.exists())


class LoadModel(unittest.TestCase):
    def test_wrong_feature_list_is_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            f = Path(root) / "ranker.json"
            f.write_text(json.dumps({"features": ["old"]}))
            with mock.patch.object(ranker, "MODEL_FILE", f), \
                    mock.patch.dict(ranker._model_cache, {"mtime": None, "model": None}), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertIsNone(ranker.load_model())


class NotUsefulRoute(unittest.TestCase):
    def test_toggle(self):
        import app as web
        with tempfile.TemporaryDirectory() as root, mock.patch.object(web, "LECTURE_FOLDER", Path(root)):
            (Path(root) / "abc").mkdir()
            (Path(root) / "abc" / "info.json").write_text(json.dumps(
                {"id": "abc", "title": "T", "status": "done", "transcript": [[0, "x"]]}), encoding="utf-8")
            client = web.app.test_client()
            body = {"time": 3, "text": "Please log in to Teams."}
            first = client.post("/api/lecture/abc/not_useful", json=body)
            self.assertEqual(first.status_code, 200, first.data)
            self.assertEqual(first.get_json()["not_useful"], [[3.0, "Please log in to Teams."]])
            self.assertEqual(client.post("/api/lecture/abc/not_useful", json=body).get_json()["not_useful"], [])
            self.assertEqual(client.post("/api/lecture/abc/not_useful", json={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

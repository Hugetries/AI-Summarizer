# AI Summarizer

Lecture Notes – a personal app that records lectures and turns them into notes, summaries,
flashcards and a quiz – on an Android phone and a Windows laptop, fully offline.

- **Speech → text:** [Whisper](https://github.com/SYSTRAN/faster-whisper) runs on the laptop (NVIDIA GPU if available).
- **Summaries that learn from you:** a logistic-regression classifier, trained on the sentences you star, picks the summary points. Until it is trained, TextRank + TF-IDF + rules do it.
- **Sentence embeddings:** [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) turns each sentence into a vector of its meaning. It is used to split lectures into topics and as classifier features. It runs offline through ONNX Runtime, which faster-whisper already installs.

## What it does

| | |
|---|---|
| **Record** | On the phone (works offline, syncs later) or on the laptop. One device records at a time. |
| **Add material** | Videos, recordings, PowerPoint (.pptx), PDF and Word (.docx) – sorted per subject. |
| **Notes** | Summary, topics, keywords, "lecturer said this is important", full transcript with search. |
| **Flashcards & quiz** | Suggested definition and fill-in-the-blank cards (you check them first), your own cards, spaced repetition. |
| **Revision sheet** | One printable page per subject: weak cards first, key points of every lecture. |
| **Learns from you** | Fix a misheard word once – it's fixed in future lectures of that subject and Whisper is told to expect it. |
| **Saves space** | Videos keep only their sound after transcribing (470 MB → ~25 MB). |
| **Backup** | One small .zip of all notes, cards and progress; safe restore. |
| **Security** | Only paired phones can connect (6-digit pairing code, per-device keys, SHA-256 hashed). |

## Folders

```
laptop/                     the laptop app (Python + Flask)
  app.py                    the server: web pages, phone connection, background worker
  lecture_summarizer.py     Whisper + summary, topics, flashcards
  document_reader.py        reads text from .pptx / .pdf / .docx
  corrections.py            learns from the words you correct
  ranker.py                 sentence embeddings + the trained summary classifier
  train.py                  trains the classifier on your highlights
  test_ranker.py            tests for the machine-learning part
  templates/                the web pages (laptop screen, print, revision sheet)
  Start Lecture App.bat     double-click to start
android/                    the phone app (Java, Android 8+)
HOW TO SET UP.txt           step-by-step setup guide
```

## Quick start (laptop)

1. Install Python 3.11 and (optional) the NVIDIA driver.
2. Run `laptop/Create desktop icon (run once).bat`, then `Allow phone to connect (run once).bat` as administrator.
3. Start the app from the desktop icon. The first start installs the libraries from `requirements.txt`.

The Whisper model is set in `laptop/app.py` (`WHISPER_MODEL`, default `large-v3-turbo`).
See **HOW TO SET UP.txt** for the phone app, pairing and everything else.

## Machine learning: teach the summary what matters to you

1. While reading notes, **star ☆** sentences you want to keep, in the Summary, Topics or Transcript tabs.
   Click **✕** on summary points that aren't useful.
2. Once 3+ lectures have 15+ stars in total:
   ```
   cd laptop
   pip install scikit-learn        # only needed for training
   python train.py
   ```
3. Restart the app. Every summary is remade with your model. Highlights and cards are kept.

**How it works**

| Step | What happens |
|---|---|
| Labels | Starred sentences = keep (1). ✕ = don't keep (0). Unmarked sentences in a marked lecture = probably not (0, weight 0.3). |
| Features (10 per sentence) | TextRank score, TF-IDF rarity, position, length, admin words, definition pattern, "important/exam" cue, keyword overlap, **embedding centrality**, **embedding TextRank** |
| Model | Standardised features → logistic regression, `class_weight="balanced"` |
| Evaluation | Grouped k-fold *by lecture*: the model is always tested on lectures it never saw. Average precision and top-10 precision are compared with the TextRank baseline. |
| Safety net | The model is only saved if it beats TextRank. Without the embedding model, or without training, the app uses the original method. |
| Deployment | Weights are exported to `ranker.json` (plain numbers). The app predicts with NumPy, so scikit-learn isn't needed at run time. |

`train.py` prints the test scores and the weight of every feature, so you can see what it learned. Example from synthetic test data:

```
                            TextRank (old)   Trained model
  Average precision                  0.967           1.000
  Top-10 precision                   1.000           1.000

  definition         +3.63
  important          +0.69
  admin_words        -0.36
```

Run the tests: `cd laptop && python -m unittest test_ranker -v` (they use a fake embedding model, so they run offline).

## Privacy

Everything stays on your own devices. Recordings, notes, quiz progress, learned
corrections, your trained model (`ranker.json`) and phone keys are listed in `.gitignore` and are never part of this repository.

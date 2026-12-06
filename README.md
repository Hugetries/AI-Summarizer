# AI Summarizer

Lecture Notes – a personal app that records lectures and turns them into notes, summaries,
flashcards and a quiz – on an Android phone and a Windows laptop, fully offline.

- **Speech → text:** [Whisper](https://github.com/SYSTRAN/faster-whisper) runs on the laptop (NVIDIA GPU if available).
- **Summaries, topics and flashcards:** no AI – plain maths (TextRank, TF-IDF, TextTiling) and rules.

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

## Privacy

Everything stays on your own devices. Recordings, notes, quiz progress, learned
corrections and phone keys are listed in `.gitignore` and are never part of this repository.

"""
corrections.py – the app LEARNS from the words you fix
=======================================================
When you correct a line in a transcript, e.g.

    "this is a lower stick assessment"  ->  "this is a low-stakes assessment"

we compare the two versions word by word and remember the fix
("lower stick" -> "low-stakes") for that SUBJECT. From then on:

  1. Whisper is told to expect "low-stakes" (so it hears it right more often)
  2. any "lower stick" it still writes in that subject is fixed automatically
  3. the same mistake elsewhere in the same lecture is fixed straight away

No AI: just comparing words and a list saved in corrections.json.
You can see and remove learned fixes in Settings.
"""

import difflib
import json
import re
import threading
from pathlib import Path

CORRECTIONS_FILE = Path(__file__).parent / "corrections.json"
lock = threading.Lock()

# Little words: fixing only these ("a" -> "the") is grammar, not a misheard term,
# and applying it to every future lecture would do more harm than good.
LITTLE_WORDS = {
    "a", "an", "the", "and", "or", "but", "so", "to", "of", "in", "on", "at", "for", "is", "are",
    "was", "were", "be", "it", "this", "that", "these", "those", "i", "you", "we", "they", "he",
    "she", "there", "their", "they're", "your", "you're", "its", "it's", "then", "than", "as",
    "with", "by", "from", "up", "out", "not", "no", "yes", "do", "does", "did", "have", "has",
    "had", "will", "would", "can", "could", "should", "my", "our", "me", "us", "him", "her",
}


def subject_key(subject):
    return (subject or "").strip().lower()


def load():
    try:
        return json.loads(CORRECTIONS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save(data):
    temp = CORRECTIONS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(CORRECTIONS_FILE)


def bare(word):
    """'Stick,' -> 'stick' (for comparing only)"""
    return re.sub(r"[^\w'-]", "", word.lower())


def find_fixes(old_text, new_text):
    """
    Compares the line before and after your edit and returns the word fixes,
    e.g. [("lower stick", "low-stakes")]. Only real term fixes count: 1-4 words,
    containing a proper word (not just "a" -> "the"), not just a comma or capital,
    and the wrong and right words must look alike (a mishearing, not a rewording).
    """
    old_words, new_words = old_text.split(), new_text.split()
    matcher = difflib.SequenceMatcher(a=[bare(w) for w in old_words], b=[bare(w) for w in new_words])
    fixes = []
    for kind, a1, a2, b1, b2 in matcher.get_opcodes():
        if kind != "replace":
            continue                                    # only REPLACED words, not added/removed ones
        wrong = " ".join(bare(w) for w in old_words[a1:a2]).strip()
        right = " ".join(w.strip(".,!?;:\"()") for w in new_words[b1:b2]).strip()
        if not wrong or not right or wrong == right.lower():
            continue
        if a2 - a1 > 4 or b2 - b1 > 4:                  # a rewritten sentence, not a misheard term
            continue
        right_words = [bare(w) for w in right.split()]
        if all(w in LITTLE_WORDS or len(w) < 3 for w in right_words):
            continue
        if len(wrong) < 3:
            continue
        # Misheard words LOOK alike ("pin box" -> "PMBOK", "a pie" -> "API").
        # "think" -> "believe" doesn't: that's you rewording, not a mistake to learn.
        letters_wrong = re.sub(r"[^a-z0-9]", "", wrong)
        letters_right = re.sub(r"[^a-z0-9]", "", right.lower())
        if difflib.SequenceMatcher(None, letters_wrong, letters_right).ratio() < 0.4:
            continue
        fixes.append((wrong, right))
    return fixes


def learn(subject, fixes):
    """Remembers the fixes for this subject. Returns how many there were."""
    if not fixes:
        return 0
    with lock:
        data = load()
        book = data.setdefault(subject_key(subject), {})
        for wrong, right in fixes:
            entry = book.get(wrong)
            if entry and entry["right"] == right:
                entry["times"] += 1
            else:
                book[wrong] = {"right": right, "times": 1}
        save(data)
    return len(fixes)


def fix_text(text, book):
    """Applies every learned fix to one piece of text. Returns (text, how many fixed)."""
    total = 0
    for wrong, entry in book.items():
        # whole words only: "lower stick" must not touch "flower sticker"
        pattern = re.compile(r"(?<![\w'-])" + r"\s+".join(map(re.escape, wrong.split())) + r"(?![\w'-])",
                             re.IGNORECASE)

        def replace(match, right=entry["right"]):
            # keep a capital letter at the start of a sentence
            if match.group()[0].isupper() and right[0].islower():
                return right[0].upper() + right[1:]
            return right
        text, count = pattern.subn(replace, text)
        total += count
    return text, total


def apply(subject, pieces):
    """Fixes a whole transcript [(time, text), ...]. Returns (pieces, how many words fixed)."""
    book = load().get(subject_key(subject), {})
    if not book:
        return pieces, 0
    fixed, total = [], 0
    for time, text in pieces:
        text, count = fix_text(text, book)
        fixed.append((time, text))
        total += count
    return fixed, total


def words_to_expect(subject, limit=40):
    """The right spellings for this subject, most-used first – Whisper gets these as hints."""
    book = load().get(subject_key(subject), {})
    ranked = sorted(book.values(), key=lambda e: e["times"], reverse=True)
    words = []
    for entry in ranked:
        if entry["right"] not in words:
            words.append(entry["right"])
    return words[:limit]


def remove(subject, wrong):
    with lock:
        data = load()
        book = data.get(subject_key(subject), {})
        book.pop(wrong, None)
        if not book:
            data.pop(subject_key(subject), None)
        save(data)

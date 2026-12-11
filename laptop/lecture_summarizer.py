# =============================================================================
#  LECTURE SUMMARIZER  (works 100% offline after setup)
# =============================================================================
#
#  WHAT THIS PROGRAM DOES (3 steps):
#
#     STEP 1: RECORD      ffmpeg listens to your microphone and saves audio
#     STEP 2: TRANSCRIBE  Whisper turns the audio into text
#     STEP 3: SUMMARIZE   Our own maths picks the most important sentences
#
#  SETUP (do once, needs internet):
#     1. Install Python   -> python.org  (tick "Add Python to PATH")
#     2. Install ffmpeg   -> Windows: winget install ffmpeg   Mac: brew install ffmpeg
#     3. Install libraries-> pip install faster-whisper numpy
#
#  HOW TO USE:
#     Record a new lecture (press q or Ctrl+C to stop recording):
#         python lecture_summarizer.py --record lecture.wav
#
#     Windows also needs your microphone name. Find it with:
#         ffmpeg -list_devices true -f dshow -i dummy
#     then:
#         python lecture_summarizer.py --record lecture.wav --mic "Microphone (Realtek Audio)"
#
#     Summarize a recording you already have:
#         python lecture_summarizer.py lecture.mp3
#
#  YOU GET 2 FILES:
#     lecture.transcript.txt  -> everything the lecturer said, with times
#     lecture.notes.md        -> keywords + summary + "important" points
# =============================================================================


# ---- Libraries we use -------------------------------------------------------

# Raised whenever this file changes in a way app.py depends on. app.py checks
# it at startup and warns you if you copied a new app.py but not this file.
FILE_VERSION = 6

import argparse      # reads the options you type, e.g. --record lecture.wav
import threading     # lets two things happen at once (live preview + lecture)
import math          # for the log() function used in the maths part
import platform      # tells us if the computer is Windows, Mac or Linux
import re            # "regular expressions": finds patterns in text
import subprocess    # lets Python run another program (ffmpeg)
import sys           # lets us stop the program with an error message
from collections import Counter   # counts things, e.g. how many times a word appears
from pathlib import Path          # makes working with file names easy

import numpy as np   # fast maths with lists of numbers (tables/matrices)

import ranker        # the machine-learning part: sentence meanings + trained classifier


# =============================================================================
#  SETTINGS  (you can change these)
# =============================================================================

# Common words that carry no meaning ("the", "and", "um"...).
# We ignore them so they don't count as "important".
# The last two lines are Malay filler words.
STOPWORDS = set("""
a about above after again against all am an and any are as at be because been before
being below between both but by can could did do does doing down during each few for
from further had has have having he her here hers him his how i if in into is it its
itself just me more most my no nor not now of off on once only or other our ours out
over own same she should so some such than that the their them then there these they
this those through to too under until up very was we were what when where which while
who whom why will with would you your yours okay ok yeah um uh like right going
gonna actually basically really know think say see get got let lets thing things
also one two well want need make go come look
i'm it's that's don't doesn't didn't can't won't isn't aren't wasn't you're we're they're
let's i'll you'll we'll they'll i've you've we've there's what's here's he's she's i'd you'd
yes yep hmm alright something anything everything nothing someone everyone everybody
anyone anybody way kind sort maybe quite sure guys class today question questions
understand mean means meant said says tell talk talking went done doing able literally
probably obviously essentially exactly course lot bit much many still even already back
just okay okey slide slides week minute minutes good great nice correct sorry
important must different take takes taking every give given keep start started put use used
using made makes making new part point example case place time times thank thanks honest
ask asked answer answers try trying look looking whole first second third last next always
never often usually maybe perhaps already able enough quite rather another other others
dan yang di ke ini itu untuk dengan ada tidak akan dalam pada juga saya kita kami
mereka dia ia atau oleh dari jadi kalau boleh nak tu ni lah kan pun
""".split())

# Words a lecturer says when something matters.
# Sentences with these words get extra points.
IMPORTANT_WORDS = [
    "important", "exam", "remember", "note that", "key point", "make sure",
    "definition", "defined as", "in summary", "to summarize", "the main",
    "will come out", "must know", "penting", "peperiksaan", "ingat",
]


# =============================================================================
#  STEP 1: RECORD AUDIO WITH FFMPEG
# =============================================================================

def record_audio(output_file, mic_name):
    """Records from the microphone until you press q or Ctrl+C."""

    # Each operating system talks to the microphone differently,
    # so we build a different ffmpeg command for each one.
    system = platform.system()

    if system == "Windows":
        if mic_name is None:
            sys.exit('Windows needs your mic name. Find it with:\n'
                     '   ffmpeg -list_devices true -f dshow -i dummy')
        mic_input = ["-f", "dshow", "-i", "audio=" + mic_name]

    elif system == "Darwin":                 # "Darwin" means macOS
        if mic_name is None:
            mic_name = "0"                   # 0 = the default mic on Mac
        mic_input = ["-f", "avfoundation", "-i", ":" + mic_name]

    else:                                    # Linux
        if mic_name is None:
            mic_name = "default"
        mic_input = ["-f", "pulse", "-i", mic_name]

    # The full ffmpeg command:
    #   -y         overwrite the file if it already exists
    #   -ac 1      mono (1 channel) – voice doesn't need stereo
    #   -ar 16000  16,000 samples per second – the quality Whisper expects
    command = ["ffmpeg", "-y"] + mic_input + ["-ac", "1", "-ar", "16000", output_file]

    print("Recording... press q (or Ctrl+C) to stop.")
    try:
        subprocess.run(command)              # runs ffmpeg and waits until it stops
    except KeyboardInterrupt:                # Ctrl+C was pressed – that's fine
        pass
    print("Saved recording to", output_file)


# =============================================================================
#  STEP 2: TURN SPEECH INTO TEXT WITH WHISPER
# =============================================================================

# Remembers if the graphics card failed, so we don't try it again every lecture
graphics_card_failed = False


def help_windows_find_nvidia_files():
    """
    The NVIDIA helper files (cuBLAS, cuDNN) installed with
        pip install nvidia-cublas-cu12 nvidia-cudnn-cu12==9.*
    end up in a folder Windows doesn't look in. This tells Windows where they are,
    so Whisper can use the graphics card. (Does nothing if they aren't installed.)
    """
    import os
    import sys
    import glob
    if os.name != "nt":
        return
    for site in sys.path:
        for folder in glob.glob(os.path.join(site, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(folder)
            except OSError:
                pass
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")


help_windows_find_nvidia_files()


def transcribe_audio(audio_file, model_size, language, on_progress=None, vocabulary=None):
    """
    Returns a list of pieces of speech. Each piece looks like:
        (12.5, "Normalization reduces redundancy.")
         ^ seconds from the start   ^ what was said

    on_progress (optional): a function we call with a number from 0.0 to 1.0
    as we go, e.g. 0.5 = halfway. The app uses it to show "45% · 3 min left".
    vocabulary (optional): words to expect, e.g. ["low-stakes", "PMBOK"] – the
    right spellings you taught it by correcting earlier transcripts.
    """
    global graphics_card_failed
    # We import Whisper here (not at the top) because it is slow to load.
    from faster_whisper import WhisperModel

    print("STEP 2: Turning speech into text (this can take a while)...")

    # First try the NVIDIA graphics card (fast). If its extra libraries
    # (CUDA / cuBLAS / cuDNN) aren't installed, we get an error like
    # "cublas64_12.dll is not found" – then we simply use the normal processor (CPU).
    if not graphics_card_failed:
        try:
            return run_whisper(WhisperModel, audio_file, model_size, language, "auto", on_progress, vocabulary)
        except (RuntimeError, OSError) as error:
            message = str(error).lower()
            if not ("cuda" in message or "cublas" in message or "cudnn" in message or ".dll" in message):
                raise   # a different problem – show it
            print("\n   Graphics card not usable (" + str(error) + ")")
            print("   -> using the normal processor (CPU) from now on. Slower, but works.")
            graphics_card_failed = True

    return run_whisper(WhisperModel, audio_file, model_size, language, "cpu", on_progress, vocabulary)


# Loaded Whisper models are kept in memory, so the next lecture (or live
# snippet) doesn't wait for loading again. One model per (purpose, size, device).
loaded_models = {}
model_locks = {}
models_lock = threading.Lock()


def get_model(WhisperModel, model_size, device, purpose="lecture"):
    key = (purpose, model_size, device)
    with models_lock:
        if key not in loaded_models:
            # The first run downloads the model (needs internet once).
            # compute_type="int8" -> a lighter mode so it runs faster on normal laptops
            loaded_models[key] = WhisperModel(model_size, device=device, compute_type="int8")
            model_locks[key] = threading.Lock()
        return loaded_models[key], model_locks[key]


PUNCTUATION_HINT = "Good morning, everyone. Today's lecture covers the key ideas. Let's begin."


def run_whisper(WhisperModel, audio_file, model_size, language, device, on_progress, vocabulary=None):
    model, lock = get_model(WhisperModel, model_size, device)
    with lock:   # one lecture at a time per model
        return run_whisper_locked(model, audio_file, language, device, on_progress, vocabulary)


def run_whisper_locked(model, audio_file, language, device, on_progress, vocabulary=None):
    # vad_filter=True skips silent parts, so it's faster and more accurate
    # condition_on_previous_text=False: on long lectures Whisper can "copy" its own
    # earlier mistakes – e.g. stop writing full stops for the rest of the hour.
    # Starting each 30-second window fresh keeps punctuation coming back.
    # initial_prompt shows it a well-punctuated example to copy at the start.
    # The words you taught it go into the prompt too: Whisper tends to use
    # words it has just "seen", so "low-stakes" beats "lower stick".
    prompt = PUNCTUATION_HINT if language in (None, "en") else ""
    if vocabulary:
        prompt = (prompt + " Terms: " + ", ".join(vocabulary) + ".").strip()
    pieces, info = model.transcribe(audio_file, language=language, vad_filter=True,
                                    condition_on_previous_text=False,
                                    initial_prompt=prompt or None)

    try:
        import ctranslate2
        using_gpu = device != "cpu" and ctranslate2.get_cuda_device_count() > 0
    except Exception:
        using_gpu = False
    print("   Using:", "NVIDIA graphics card (fast)" if using_gpu else "processor / CPU")
    print("   Language detected:", info.language)
    print("   Lecture length:", round(info.duration / 60, 1), "minutes")
    if on_progress:
        on_progress(0.0)

    results = []
    for piece in pieces:   # the real work happens here, piece by piece
        results.append((piece.start, piece.text.strip()))
        fraction = min(piece.end / info.duration, 1.0) if info.duration else 1.0
        print(f"\r   Progress: {fraction * 100:.0f}%", end="")   # \r = overwrite same line
        if on_progress:
            on_progress(fraction)
    print()
    if on_progress:
        on_progress(1.0)
    return results


LIVE_MODEL = "base"   # small + fast, just for the live preview while recording


def transcribe_snippet(audio_file, language=None):
    """
    LIVE TRANSCRIPT: turns a short piece of audio (about 15 seconds) into text,
    quickly, while you're still recording. Uses a small fast model that stays
    loaded. The proper transcript is still made from the full recording later.
    """
    global graphics_card_failed
    from faster_whisper import WhisperModel

    def run(device):
        model, lock = get_model(WhisperModel, LIVE_MODEL, device, purpose="live")
        with lock:
            pieces, _ = model.transcribe(audio_file, language=language, vad_filter=True,
                                         beam_size=1)   # beam_size=1 = fastest
            return " ".join(piece.text.strip() for piece in pieces).strip()

    if not graphics_card_failed:
        try:
            return run("auto")
        except (RuntimeError, OSError) as error:
            message = str(error).lower()
            if not ("cuda" in message or "cublas" in message or "cudnn" in message or ".dll" in message):
                raise
            graphics_card_failed = True
    return run("cpu")


def shrink_to_audio(video_file, audio_file):
    """
    Keeps only the SOUND of a video, as a small speech-quality audio file
    (Opus, 24 kbit/s mono): a 400 MB lecture video becomes about 20 MB.
    Whisper only ever needs the sound, so "Transcribe again" still works.
    Uses PyAV (it comes with faster-whisper) – nothing extra to install.
    """
    import av
    with av.open(str(video_file)) as source, av.open(str(audio_file), "w", format="ogg") as target:
        sound = source.streams.audio[0]
        out = target.add_stream("libopus", rate=16000)
        out.layout = "mono"
        out.bit_rate = 24000
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in source.decode(sound):
            for small in resampler.resample(frame):
                for packet in out.encode(small):
                    target.mux(packet)
        for small in resampler.resample(None):        # the last bit still in the resampler
            for packet in out.encode(small):
                target.mux(packet)
        for packet in out.encode(None):               # and in the encoder
            target.mux(packet)


def audio_length_seconds(audio_file):
    """How long a recording is, in seconds (0 if we can't tell)."""
    try:
        import av   # comes with faster-whisper; reads audio/video files
        with av.open(str(audio_file)) as container:
            if container.duration:
                return container.duration / 1_000_000   # av counts in millionths of a second
            stream = container.streams.audio[0]
            return float(stream.duration * stream.time_base)
    except Exception:
        return 0


# =============================================================================
#  STEP 3: SUMMARIZE (our own maths, no AI)
# =============================================================================
#
#  THE IDEA IN SIMPLE WORDS:
#    - An important sentence uses the lecture's main words (e.g. "normalization").
#    - An important sentence is SIMILAR to many other sentences, because the
#      lecturer keeps coming back to the main topic.
#    - So we give every sentence a score based on how connected it is to the
#      others, then keep the highest-scoring ones.
#    This method is called "TextRank". It's the same idea Google used to rank
#    web pages: a page is important if many other pages link to it.
# -----------------------------------------------------------------------------

def word_root(word):
    """
    Treats different forms of a word as ONE word, so "table" and "tables"
    count together:  tables -> table,  dependencies -> dependency,
    matches -> match,  indexes -> index.   ("class", "status", "analysis" stay.)
    """
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is", "'s")):
        return word[:-1]
    if word.endswith("'s"):
        return word[:-2]
    return word


def get_words(sentence):
    """'The Databases are NORMALIZED.' -> ['database', 'normalized']"""
    all_words = re.findall(r"[a-zA-Z][a-zA-Z'-]+", sentence.lower())

    useful_words = []
    for word in all_words:
        root = word_root(word)
        if word not in STOPWORDS and root not in STOPWORDS and len(root) > 2:
            useful_words.append(root)
    return useful_words


# Filler words at the START of a sentence ("Okay so basically, ...")
FILLER_AT_START = re.compile(
    r"^(?:(?:okay|ok|so|um+|uh+|er+|ah+|right|alright|all right|now|well|basically|"
    r"actually|and|but|like|you know|yeah|yes|jadi|okey|haa)\b[\s,.]*)+",
    re.IGNORECASE)
# Filler words in the MIDDLE ("the, um, primary key")
FILLER_INSIDE = re.compile(r",?\s*\b(?:um+|uh+|er+|ah+|you know)\b,?", re.IGNORECASE)
REPEATED_WORD = re.compile(r"\b(\w+)(\s+\1\b)+", re.IGNORECASE)   # "the the" -> "the"


def clean_sentence(sentence):
    """Makes a spoken sentence read better in the notes:
    'Okay so basically, um, the the primary key is unique.' -> 'The primary key is unique.'"""
    text = FILLER_AT_START.sub("", sentence)
    text = FILLER_INSIDE.sub("", text)
    text = REPEATED_WORD.sub(r"\1", text)
    text = re.sub(r"\s+([,.!?])", r"\1", text)    # no space before punctuation
    text = re.sub(r"\s{2,}", " ", text).strip(" ,")
    if len(text) < 8:                             # cleaned too much – keep the original
        return sentence
    return text[0].upper() + text[1:]


def has_important_word(sentence):
    """True if the lecturer used a word like 'important' or 'exam'."""
    sentence = sentence.lower()
    for cue in IMPORTANT_WORDS:
        if cue in sentence:
            return True
    return False


MAX_WORDS = 40     # a "sentence" in the notes is never longer than this
SOFT_WORDS = 28    # at a natural pause (end of a Whisper piece), finish sentences this long

# Spoken English often has no full stops in the transcript (Whisper sometimes
# stops adding them on long recordings). Lecturers do pause with words like
# "yeah", "alright", "okay" – we use those as extra places to cut.
JOIN_WORDS = {"so", "and", "but", "because", "then", "now", "which", "where", "when", "right",
              "basically", "therefore", "otherwise", "however"}
SPOKEN_BREAKS = re.compile(r"(?<=[.!?])\s+|\s+(?=(?:yeah|alright|all right|okay|ok)\b[,.]?\s)",
                           re.IGNORECASE)


def make_sentences(pieces):
    """
    Turns Whisper's pieces of speech into sentences, each with the time it starts.
    Cuts at . ! ? – and, when there's no punctuation, at pauses and at spoken
    breaks like "yeah"/"alright", so no sentence ever becomes a huge block.
    """
    sentences = []
    buffer, start = [], None

    def finish():
        nonlocal buffer, start
        text = " ".join(buffer).strip()
        words = text.split()
        if len(words) > MAX_WORDS:
            # Too long: cut at the last natural join (", so", " and", " but"...) after 12 words,
            # and keep the rest for the next sentence
            cut = None
            for i in range(len(words) - 4, 12, -1):
                if words[i].lower().strip(",") in JOIN_WORDS:
                    cut = i
                    break
            cut = cut or MAX_WORDS
            rest_start = start
            buffer = [" ".join(words[cut:])]
            text = " ".join(words[:cut])
            if len(get_words(text)) >= 4 or has_important_word(text):
                sentences.append((start, tidy(text)))
            start = rest_start
            if len(words) - cut > MAX_WORDS:
                finish()          # still too long – cut again
            return
        # Skip tiny bits like "Okay." – unless it says "This is important!"
        if text and (len(get_words(text)) >= 4 or has_important_word(text)):
            sentences.append((start, tidy(text)))
        buffer, start = [], None

    for piece_time, text in pieces:
        if buffer and start is None:
            start = piece_time
        for part in SPOKEN_BREAKS.split(text):
            part = part.strip()
            if not part:
                continue
            if start is None:
                start = piece_time
            buffer.append(part)
            words = len(" ".join(buffer).split())
            if part[-1] in ".!?" or words >= MAX_WORDS + 10:
                finish()
        # End of a Whisper piece = a natural pause in speech
        if buffer and len(" ".join(buffer).split()) >= SOFT_WORDS:
            finish()
    finish()
    return sentences


def tidy(text):
    """Capital letter at the start. A sentence we had to cut (no full stop in the
    transcript) ends with "…" so you can see the thought carries on."""
    text = text.strip(" ,")
    if not text:
        return text
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?…" else text + "…"


def score_words(sentence_words):
    """
    Gives every word a weight (TF-IDF idea):
      - A word used in FEW sentences is special (e.g. "normalization") -> high weight
      - A word used in ALMOST ALL sentences is ordinary -> low weight
    """
    total_sentences = len(sentence_words)

    # How many sentences contain each word?
    sentences_containing = Counter()
    for words in sentence_words:
        for word in set(words):              # set() so each word counts once per sentence
            sentences_containing[word] += 1

    weight = {}
    for word, count in sentences_containing.items():
        weight[word] = math.log((total_sentences + 1) / (count + 1)) + 1
    return weight


def sentence_to_numbers(sentence_words, word_list, weight):
    """
    Turns each sentence into a row of numbers (one number per word in the lecture),
    so the computer can compare sentences with maths.
    """
    table = np.zeros((len(sentence_words), len(word_list)))   # start with all zeros
    column_of = {word: i for i, word in enumerate(word_list)}  # word -> column number

    for row, words in enumerate(sentence_words):
        for word, times_used in Counter(words).items():
            table[row, column_of[word]] = times_used * weight[word]

    # Make every row the same "length" so long sentences don't win just by being long
    lengths = np.linalg.norm(table, axis=1, keepdims=True)
    lengths[lengths == 0] = 1                # avoid dividing by zero
    return table / lengths


def rank_sentences(table):
    """
    TextRank: sentences "vote" for the sentences they are similar to.
    We repeat the voting 50 times so the scores settle down.
    """
    # similarity[i][j] = how alike sentence i and sentence j are (0 to 1)
    similarity = np.clip(table @ table.T, 0, None)   # meanings can be "opposite" (<0): no negative votes
    np.fill_diagonal(similarity, 0)          # a sentence can't vote for itself

    # Each sentence shares out its votes, so every row adds up to 1
    row_totals = similarity.sum(axis=1, keepdims=True)
    row_totals[row_totals == 0] = 1
    votes = similarity / row_totals

    count = len(table)
    scores = np.ones(count) / count          # everyone starts with the same score
    for _ in range(50):
        # 0.85 = how much a score comes from votes (standard PageRank value)
        scores = 0.15 / count + 0.85 * (votes.T @ scores)
    return scores


# Classroom admin talk – useful in class, not in revision notes. Sentences full
# of these get fewer points, so the summary shows what was TAUGHT.
ADMIN_WORDS = {"login", "log", "microsoft", "account", "teams", "attendance", "wayground", "quizizz",
               "moodle", "qr", "otp", "link", "chat", "camera", "mic", "microphone", "mute", "break",
               "email", "submission", "submit", "deadline", "tutorial", "tutor", "lecturer", "poll",
               "join", "joining", "online", "assessment", "marks", "grade", "dialect", "attire"}


def analyse(pieces):
    """
    Everything the summary needs to know about each sentence. Shared with
    train.py, so the model is trained on exactly the numbers the app uses.
    Returns None for an empty transcript.
    """
    # 3a. Split the transcript into sentences
    sentences = make_sentences(pieces)
    if len(sentences) == 0:
        return None
    count = len(sentences)

    # 3b. Get the useful words in each sentence
    sentence_words = []
    for time, sentence in sentences:
        sentence_words.append(get_words(sentence))

    # 3c. Weigh the words, turn sentences into numbers, then rank them
    weight = score_words(sentence_words)
    word_list = sorted(weight.keys())
    table = sentence_to_numbers(sentence_words, word_list, weight)
    textrank = rank_sentences(table)
    scores = textrank.copy()

    # 3c+. Teaching beats admin: fewer points for classroom-admin sentences,
    #      more for sentences that explain or define something
    admin_counts, is_definition = [], []
    for i, (time, sentence) in enumerate(sentences):
        lowered = sentence.lower()
        words = re.findall(r"[a-z']+", lowered)
        admin_counts.append(sum(1 for w in words if w in ADMIN_WORDS))
        is_definition.append(bool(any(compiled.match(sentence) for compiled, _ in COMPILED_PATTERNS)
                                  or re.search(r"\b(is|are) (a|an|the|called|known as)\b", lowered)))
        if admin_counts[i] >= 2:
            scores[i] *= 0.5
        if is_definition[i]:
            scores[i] *= 1.3

    # 3d. Extra points when the lecturer says "important", "exam", etc.
    #     If the sentence is short like "This is important!", it's talking about
    #     the sentence BEFORE it, so that one gets the points instead.
    flagged_positions = set()
    for i in range(len(sentences)):
        time, sentence = sentences[i]
        if has_important_word(sentence):
            if len(sentence_words[i]) < 5 and i > 0:
                target = i - 1
            else:
                target = i
            scores[target] = scores[target] * 1.5
            flagged_positions.add(target)

    # 3f (early). Keywords = words used at least twice that are also "special"
    times_used = Counter()
    for words in sentence_words:
        times_used.update(words)
    keyword_score = {}
    for word, used in times_used.items():
        if used >= 2 and word not in ADMIN_WORDS:
            keyword_score[word] = used * weight[word]
    keyword_roots = sorted(keyword_score, key=keyword_score.get, reverse=True)

    # 3g (ML). Sentence meanings (None if the embedding model isn't available)
    embeddings = ranker.embed([s for _, s in sentences])

    # The numbers the classifier looks at – same order as ranker.FEATURES
    top_keywords = set(keyword_roots[:15])
    if embeddings is not None:
        centre = embeddings.mean(axis=0)
        centrality = embeddings @ (centre / max(np.linalg.norm(centre), 1e-9))
        embed_rank = rank_sentences(embeddings) * count
    else:
        centrality = embed_rank = np.zeros(count)
    features = np.array([[
        textrank[i] * count,
        float(np.mean([weight[w] for w in words])) if words else 0.0,
        i / max(count - 1, 1),
        math.log1p(len(words)),
        min(admin_counts[i], 3),
        float(is_definition[i]),
        float(i in flagged_positions),
        len(set(words) & top_keywords) / len(words) if words else 0.0,
        float(centrality[i]),
        float(embed_rank[i]),
    ] for i, words in enumerate(sentence_words)])

    return {"sentences": sentences, "sentence_words": sentence_words, "weight": weight,
            "table": table, "rule_scores": scores, "flagged_positions": flagged_positions,
            "keyword_roots": keyword_roots, "times_used": times_used,
            "embeddings": embeddings, "features": features}


def summarize(pieces, how_many_sentences=None, how_many_keywords=15):
    """Runs the whole Step 3 and returns keywords, summary and flagged points."""
    a = analyse(pieces)
    if a is None:
        return {"keywords": [], "summary": [], "flagged": [], "sections": [], "flashcards": [], "ranker": None}
    sentences, sentence_words, weight = a["sentences"], a["sentence_words"], a["weight"]
    flagged_positions, times_used = a["flagged_positions"], a["times_used"]

    # Longer lecture = longer summary: about one sentence per 5 minutes (8 to 25)
    if how_many_sentences is None:
        minutes = (pieces[-1][0] if pieces else 0) / 60
        how_many_sentences = max(8, min(25, round(minutes / 5)))

    # Trained on your highlights? Let the classifier choose. Otherwise TextRank + rules.
    model = ranker.load_model()
    if model and model.get("uses_embeddings") and a["embeddings"] is None:
        model = None                     # it needs meanings we couldn't compute today
    scores = ranker.predict(model, a["features"]) if model else a["rule_scores"]

    flagged = []
    for i in sorted(flagged_positions):
        flagged.append(sentences[i])

    # 3e. Pick the best sentences, then put them back in the order they were said
    best_first = np.argsort(scores)[::-1]                 # positions, highest score first
    # Skip near-repeats: lecturers say the same definition twice, and both copies score the same
    meaning = a["embeddings"] if a["embeddings"] is not None else a["table"]
    picked = []
    for i in best_first:
        if len(picked) == how_many_sentences:
            break
        if not picked or float(np.max(meaning[picked] @ meaning[i])) < DUPLICATE_SIMILARITY:
            picked.append(i)
    chosen = sorted(picked)                               # top ones, back in time order
    summary = []
    for i in chosen:
        # Sentences right next to each other (often one thought cut in two) become one point
        if (summary and i - 1 in chosen and summary[-1][1].endswith("…")
                and len(summary[-1][1].split()) < 70):
            prev_time, prev_text = summary[-1]
            summary[-1] = (prev_time, prev_text.rstrip("…") + " " + sentences[i][1][0].lower() + sentences[i][1][1:])
        else:
            summary.append(sentences[i])

    # 3f. Keywords (worked out in analyse)
    keyword_roots = a["keyword_roots"][:how_many_keywords]
    keywords = [nice_form(root, sentences) for root in keyword_roots]

    # 3g. Split the lecture into topics, each with its own mini-summary.
    #     Meanings find topic changes even when the lecturer switches words.
    meaning = a["embeddings"] if a["embeddings"] is not None else a["table"]
    sections = split_into_topics(sentences, sentence_words, meaning, scores, weight)

    # 3h. Flashcards from sentences like "X is defined as Y" / "A program is a ..."
    key_terms = set(sorted(weight, key=lambda w: times_used.get(w, 0) * weight[w], reverse=True)[:40])
    flashcards = make_flashcards(sentences, key_terms)

    # 3i. Remove "okay so basically, um..." from the sentences shown in the notes
    #     (the full transcript keeps every word)
    summary = [(t, clean_sentence(s)) for t, s in summary]
    flagged = [(t, clean_sentence(s)) for t, s in flagged]

    # 3j. Fill-in-the-blank cards from the summary: lectures rarely say "X is
    #     defined as...", but every summary point has key words worth knowing
    taken = {card["question"].lower() for card in flashcards}
    for card in make_blank_cards(summary, keyword_roots):
        if card["question"].lower() not in taken:
            flashcards.append(card)
    for topic in sections:
        topic["points"] = [(t, clean_sentence(s)) for t, s in topic["points"]]

    return {"keywords": keywords, "summary": summary, "flagged": flagged,
            "sections": sections, "flashcards": flashcards, "ranker": ranker.model_id(model)}


def make_blank_cards(summary, keyword_roots, limit=15):
    """
    "Every project is limited by its _____, time and cost."  ->  answer: scope
    Hides the most important key word in each summary point. No AI: it only
    uses the lecture's own keyword list (most important first).
    """
    # Everyday words make useless blanks ("how this _____ is...")
    generic = {"work", "working", "worked", "thing", "people", "person", "need", "want", "get",
               "got", "make", "made", "use", "used", "student", "group", "time", "way", "idea",
               "lot", "part", "point", "right", "today", "day", "week", "year", "name", "box"}
    rank = {root: i for i, root in enumerate(keyword_roots)
            if root not in generic and len(root) >= 4}
    cards = []
    used = Counter()                            # how often each word was already an answer
    for time, sentence in summary:
        words = len(sentence.split())
        if words < 8 or words > 45:            # too short to give a hint / too long for a card
            continue
        # Pick the key word that was used as an answer the fewest times so far,
        # then the most important one – so not every card is "_____ = project"
        best, best_key = None, None
        for match in re.finditer(r"[A-Za-z][A-Za-z'-]+", sentence):
            if match.start() == 0:              # don't blank the very first word
                continue
            root = word_root(match.group().lower())
            if root in rank:
                key = (used[root], rank[root])
                if best is None or key < best_key:
                    best, best_key = match, key
        if best is None or best_key[0] >= 2:     # same answer twice already – skip
            continue
        used[word_root(best.group().lower())] += 1
        question = "Fill in the blank: " + sentence[:best.start()] + "_____" + sentence[best.end():]
        cards.append({"time": time, "question": question, "answer": best.group(), "type": "blank"})
        if len(cards) >= limit:
            break
    return cards


def nice_form(root, sentences):
    """Shows a keyword the way the lecturer said it: 'dependency' rather than a made-up root."""
    forms = Counter()
    for _, sentence in sentences:
        for word in re.findall(r"[a-zA-Z][a-zA-Z'-]+", sentence.lower()):
            if word_root(word) == root:
                forms[word] += 1
    if root in forms:            # the plain form was said – use it ("table", not "tables")
        return root
    return forms.most_common(1)[0][0] if forms else root


# =============================================================================
#  TOPICS: where does the lecturer move on to something new?
# =============================================================================
#
#  THE IDEA ("TextTiling"):
#    Compare the 4 sentences BEFORE each point with the 4 sentences AFTER it.
#    - Same topic      -> they share lots of words -> high similarity
#    - Topic changes   -> different words           -> similarity drops (a "valley")
#    The deepest valleys are where new topics start.
# -----------------------------------------------------------------------------

WINDOW = 4                 # sentences on each side to compare
DUPLICATE_SIMILARITY = 0.9 # summary points this alike (0-1) count as the same point
MIN_SENTENCES_PER_TOPIC = 8


def split_into_topics(sentences, sentence_words, table, scores, weight):
    count = len(sentences)
    if count < MIN_SENTENCES_PER_TOPIC * 2:
        boundaries = []                       # too short to split – one topic
    else:
        # Similarity at every gap between sentence i-1 and sentence i
        similarity = {}
        for i in range(WINDOW, count - WINDOW + 1):
            before = table[i - WINDOW:i].sum(axis=0)
            after = table[i:i + WINDOW].sum(axis=0)
            size = np.linalg.norm(before) * np.linalg.norm(after)
            similarity[i] = float(before @ after / size) if size else 0.0

        # How deep is each valley? (climb up on both sides, measure the drop)
        gaps = sorted(similarity)
        depth = {}
        for n, i in enumerate(gaps):
            left = similarity[i]
            for j in reversed(gaps[:n]):
                if similarity[j] < left:
                    break
                left = similarity[j]
            right = similarity[i]
            for j in gaps[n + 1:]:
                if similarity[j] < right:
                    break
                right = similarity[j]
            depth[i] = (left - similarity[i]) + (right - similarity[i])

        # Keep valleys deeper than average, deepest first, not too close together
        values = list(depth.values())
        cutoff = float(np.mean(values) + np.std(values) / 2)
        max_topics = min(count // MIN_SENTENCES_PER_TOPIC, 10)
        boundaries = []
        for i in sorted(depth, key=depth.get, reverse=True):
            if depth[i] <= cutoff or len(boundaries) >= max_topics - 1:
                break
            if all(abs(i - b) >= MIN_SENTENCES_PER_TOPIC for b in boundaries) \
                    and i >= MIN_SENTENCES_PER_TOPIC and count - i >= MIN_SENTENCES_PER_TOPIC:
                boundaries.append(i)
        boundaries.sort()

    # Build each topic: its time, a name from its top words, and its best sentences
    topics = []
    starts = [0] + boundaries
    ends = boundaries + [count]
    for start, end in zip(starts, ends):
        word_score = Counter()
        for words in sentence_words[start:end]:
            for word in words:
                word_score[word] += weight[word]
        name_words = [nice_form(w, sentences[start:end]) for w, _ in word_score.most_common(3)]

        best = sorted(range(start, end), key=lambda i: scores[i], reverse=True)[:3]
        topics.append({
            "start": sentences[start][0],
            "name": ", ".join(name_words) if name_words else "Topic",
            "points": [sentences[i] for i in sorted(best)],
        })
    return topics


# =============================================================================
#  FLASHCARDS: find definitions the lecturer said out loud
# =============================================================================
#   "Normalization is defined as organizing tables to reduce redundancy."
#      -> Q: What is normalization?   A: organizing tables to reduce redundancy
# -----------------------------------------------------------------------------

DEFINITION_PATTERNS = [
    r"(?P<term>.+?)\s+(?:is|are)\s+defined\s+as\s+(?P<meaning>.+)",
    r"the\s+definition\s+of\s+(?P<term>.+?)\s+is\s+(?P<meaning>.+)",
    r"(?P<term>.+?)\s+(?:refers|refer)\s+to\s+(?P<meaning>.+)",
    r"(?P<term>.+?)\s+stands\s+for\s+(?P<meaning>.+)",
    r"(?P<term>.+?)\s+means\s+(?P<meaning>.+)",
    # Malay
    r"(?P<term>.+?)\s+(?:ialah|bermaksud|merujuk\s+kepada|didefinisikan\s+sebagai)\s+(?P<meaning>.+)",
    # Slides and notes: "Program: a group of related projects"  /  "Scope – the work to be done"
    r"(?P<term>[A-Za-z][^:–—]{1,60}?)\s*[:–—]\s+(?P<meaning>[A-Za-z].{12,})",
]

# Words that can't be a real term ("It means...", "which means...")
NOT_A_TERM = {"it", "this", "that", "which", "what", "who", "he", "she", "they", "there",
              "ini", "itu", "ia", "dia", "mereka", "yang", "so", "basically"}
FILLER_START = ("so ", "okay ", "ok ", "now ", "and ", "basically ", "well ", "alright ",
                "right ", "um ", "uh ", "then ", "actually ", "also ", "jadi ", "okey ")


# Prepared once. Patterns that start with the term are checked from the START of
# the sentence only ("match"), which is fast even for very long sentences.
# (Searching everywhere made long run-on sentences take minutes and froze the app.)
COMPILED_PATTERNS = [(re.compile(p, re.IGNORECASE), p.startswith("(?P<term>")) for p in DEFINITION_PATTERNS]


# "A program is a group of related projects" -> only used when "program" is one
# of the lecture's key terms, otherwise "This is a good example" would become a card.
IS_A_PATTERN = re.compile(r"\b(?P<term>[A-Za-z][\w-]*(?:\s+[A-Za-z][\w-]*){0,2})\s+(?P<verb>is|are)\s+"
                          r"(?P<meaning>(?:a|an|the)\s+[^.?!]+)", re.IGNORECASE)
NOT_A_DEFINITION = re.compile(r"\b(honest|i think|i'm|you know|i guess|probably|maybe|example)\b", re.IGNORECASE)
NOT_A_TERM = {"this", "that", "it", "there", "here", "which", "what", "who", "one", "thing", "answer", "idea"}


def make_flashcards(sentences, key_terms=None, limit=30):
    cards = []
    seen = set()
    key_terms = key_terms or set()
    for time, sentence in sentences:
        patterns = list(COMPILED_PATTERNS)
        if key_terms:
            patterns.append((IS_A_PATTERN, "is_a"))
        for compiled, starts_with_term in patterns:
            if starts_with_term == "is_a":
                match = None
                for candidate in compiled.finditer(sentence):
                    words_ = re.findall(r"[a-zA-Z][a-zA-Z'-]+", candidate.group("term").lower())
                    # drop little words in front: "a program" -> "program"
                    while words_ and words_[0] in ("a", "an", "the", "what", "so", "and", "this", "that", "it's"):
                        words_.pop(0)
                    meaning_ = candidate.group("meaning")
                    if (words_ and word_root(words_[-1]) in key_terms and words_[-1] not in NOT_A_TERM
                            and all(w not in STOPWORDS for w in words_)
                            and len(get_words(meaning_)) >= 3
                            and 5 <= len(meaning_.split()) <= 30 and not NOT_A_DEFINITION.search(meaning_)
                            and any(w in key_terms for w in get_words(meaning_))):
                        match = candidate
                        break
                if not match:
                    continue
            else:
                match = compiled.match(sentence) if starts_with_term else compiled.search(sentence)
                if not match:
                    continue
            pattern = compiled.pattern
            term = re.split(r"[,;:]", match.group("term"))[-1].strip()
            lowered = term.lower()
            changed = True
            while changed:                      # remove "so", "okay", ... at the start
                changed = False
                for filler in FILLER_START:
                    if lowered.startswith(filler):
                        term, lowered = term[len(filler):], lowered[len(filler):]
                        changed = True
            meaning = match.group("meaning").strip()
            if meaning.endswith("?"):           # "Cost: what should it cost?" is a question, not an answer
                continue
            meaning = meaning.rstrip(".!…")

            words = term.split()
            if not (1 <= len(words) <= 6) or len(meaning.split()) < 3:
                continue
            if words[-1].lower() in NOT_A_TERM or words[0].lower() in NOT_A_TERM:
                continue
            if lowered in seen:
                continue
            seen.add(lowered)
            if not (words[0].isupper() and len(words[0]) > 1):   # "A key" -> "a key", but keep "TCP"
                term = term[0].lower() + term[1:]
            malay = "(?:ialah" in pattern
            verb = "are" if (match.groupdict().get("verb") or "").lower() == "are" else "is"
            question = f"Apakah {term}?" if malay else f"What {verb} {term}?"
            cards.append({"time": time, "question": question,
                          "answer": meaning[0].upper() + meaning[1:]})
            break                               # one card per sentence
        if len(cards) >= limit:
            break
    return cards


# =============================================================================
#  SAVING THE RESULTS
# =============================================================================

def time_label(seconds, unit=""):
    """75 -> '01:15'   and   3725 -> '1:02:05'   (documents: 12, "Slide" -> 'Slide 12')"""
    if unit:
        return f"{unit} {int(seconds)}"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def save_transcript(file_name, pieces, unit=""):
    lines = []
    for start_time, text in pieces:
        lines.append(f"[{time_label(start_time, unit)}] {text}")
    Path(file_name).write_text("\n".join(lines), encoding="utf-8")


def save_notes(file_name, title, result, unit=""):
    lines = []
    lines.append(f"# Lecture notes: {title}")
    lines.append("")
    lines.append("## Keywords")
    lines.append(", ".join(result["keywords"]))
    lines.append("")
    lines.append("## Summary (most important sentences, in order)")
    for time, sentence in result["summary"]:
        lines.append(f"- [{time_label(time, unit)}] {sentence}")

    if result["flagged"]:
        lines.append("")
        lines.append("## Lecturer said these are important")
        for time, sentence in result["flagged"]:
            lines.append(f"- [{time_label(time, unit)}] {sentence}")

    if result.get("sections") and len(result["sections"]) > 1:
        lines.append("")
        lines.append("## By topic")
        for number, topic in enumerate(result["sections"], 1):
            lines.append(f"### {number}. {topic['name']}  [{time_label(topic['start'], unit)}]")
            for time, sentence in topic["points"]:
                lines.append(f"- {sentence}")

    if result.get("flashcards"):
        lines.append("")
        lines.append("## Flashcards")
        for card in result["flashcards"]:
            lines.append(f"- **Q:** {card['question']}  \n  **A:** {card['answer']}")

    Path(file_name).write_text("\n".join(lines) + "\n", encoding="utf-8")


# =============================================================================
#  MAIN PROGRAM (this is what runs when you type: python lecture_summarizer.py)
# =============================================================================

def main():
    # Describe the options the user can type
    parser = argparse.ArgumentParser(description="Record, transcribe and summarize a lecture")
    parser.add_argument("audio", nargs="?", help="audio/video file to summarize")
    parser.add_argument("--record", help="record from the mic into this file first")
    parser.add_argument("--mic", help="microphone name (needed on Windows)")
    parser.add_argument("--model", default="small",
                        help="Whisper size: tiny, base, small, medium, large-v3 "
                             "(bigger = more accurate but slower)")
    parser.add_argument("--language", default=None,
                        help="en or ms (leave empty to auto-detect)")
    parser.add_argument("--sentences", type=int, default=10,
                        help="how many sentences in the summary")
    options = parser.parse_args()

    # STEP 1: record (only if --record was used)
    if options.record:
        print("STEP 1: Recording")
        record_audio(options.record, options.mic)
        options.audio = options.record

    if not options.audio:
        parser.error("give an audio file, or use --record")

    audio = Path(options.audio)
    if not audio.exists():
        sys.exit(f"File not found: {audio}")

    # STEP 2: speech -> text
    pieces = transcribe_audio(str(audio), options.model, options.language)
    transcript_file = audio.with_suffix(".transcript.txt")   # lecture.mp3 -> lecture.transcript.txt
    save_transcript(transcript_file, pieces)

    # STEP 3: text -> summary
    print("STEP 3: Summarizing...")
    result = summarize(pieces, how_many_sentences=options.sentences)
    notes_file = audio.with_suffix(".notes.md")
    save_notes(notes_file, audio.stem, result)

    print("Done!")
    print("   Transcript:", transcript_file)
    print("   Notes:     ", notes_file)


# This line means: only run main() when you start this file directly
if __name__ == "__main__":
    main()

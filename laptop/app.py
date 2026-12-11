# =============================================================================
#  LECTURE APP – the "brain" that runs on your LAPTOP
# =============================================================================
#
#  HOW IT WORKS:
#     Your laptop runs this small server. It does the heavy work
#     (Whisper + summary). Two things talk to it:
#       - the ANDROID APP on your phone  (records, sends audio, shows notes)
#       - a WEB PAGE on the laptop       (http://localhost:5000)
#
#     Only ONE device can record at a time. If the laptop is recording,
#     the phone app says "Laptop is recording" (and the other way round).
#
#     LAPTOP OFF? The phone app still records and keeps the audio.
#     Next time the laptop app is running on the same WiFi, the phone finds
#     it by itself and sends everything over.
#
#  RUN:
#     Double-click "Start Lecture App.bat"  (or type: python app.py)
#
#  FILES:
#     app.py                 <- this file (the server)
#     lecture_summarizer.py  <- Whisper + TextRank code
#     templates/index.html   <- the laptop web page
#     lectures/              <- created automatically; all recordings + notes
# =============================================================================

import hashlib
import hmac
import copy
import json
import os
import secrets
import queue
import random
import re
import shutil
import tempfile
import socket
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, send_file, jsonify, render_template, request

import lecture_summarizer as summarizer   # our code from before
import document_reader                  # reads slides, PDF and Word files
import corrections                      # learns from the words you fix
import ranker                           # trained "is this sentence worth keeping?" model

# Copied a new app.py but not the other files? Say so clearly instead of
# failing later with a confusing error.
if getattr(summarizer, "FILE_VERSION", 0) < 6:
    print("!" * 70)
    print("  lecture_summarizer.py is an OLD version. Copy the new one into this folder:")
    print("  ", Path(summarizer.__file__).resolve())
    print("  then close this window and start the app again.")
    print("!" * 70)


# ---- Settings ---------------------------------------------------------------
LECTURE_FOLDER = Path(__file__).parent / "lectures"   # where everything is saved
WHISPER_MODEL = "large-v3-turbo"   # tiny / base / small / medium / large-v3-turbo (best with your NVIDIA card)
SUMMARY_SENTENCES = None    # None = grows with the lecture (8 to 25 points); or a fixed number
SPEED_FILE = Path(__file__).parent / "speed.json"   # how fast THIS laptop transcribes
SETTINGS_FILE = Path(__file__).parent / "settings.json"   # your choices, e.g. auto-delete audio
QUIZ_FILE = Path(__file__).parent / "quiz_progress.json"  # how well you know each flashcard
DEVICES_FILE = Path(__file__).parent / "paired_devices.json"   # phones allowed to connect
LANGUAGES = {"auto": None, "en": "en", "ms": "ms"}   # what Whisper should listen for
SUMMARY_VERSION = 5   # bump when the summary method improves -> old lectures are redone
PORT = 5000                 # the phone app talks to this
FIND_PORT = 5001            # the phone shouts "where's the laptop?" on this port

LECTURE_FOLDER.mkdir(exist_ok=True)
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024   # allow uploads up to 1 GB


# =============================================================================
#  "ONLY ONE DEVICE RECORDS AT A TIME"
# =============================================================================
#  We keep a note of who is recording. Before a device starts, it asks the
#  server "can I record?". If someone else is already recording, the answer
#  is no. When the recording is uploaded (or cancelled), the note is cleared.

recorder = {"device": None, "since": 0}
recorder_lock = threading.Lock()     # stops two devices claiming at the same moment
MAX_RECORDING_HOURS = 4              # if a device vanishes, free the lock after this


def current_recorder():
    """Who is recording right now? (None if nobody)"""
    if recorder["device"] and time.time() - recorder["since"] > MAX_RECORDING_HOURS * 3600:
        recorder["device"] = None    # forgotten recording – free it up
    return recorder["device"]


# =============================================================================
#  SAVING / LOADING LECTURE INFO
# =============================================================================
#  Every lecture gets its own folder:  lectures/<id>/
#     audio.webm (or .m4a/.mp3)  the recording
#     info.json                  title, date, status, summary

def save_info(info):
    folder = LECTURE_FOLDER / info["id"]
    if not folder.exists():      # the lecture was deleted meanwhile – nothing to save
        return
    # Write to a temporary file first, then swap it in. That way the page never
    # reads a half-written file (which caused a "500" error before).
    temp = folder / "info.json.tmp"
    temp.write_text(json.dumps(info, indent=2), encoding="utf-8")
    # On Windows the swap fails if another program has info.json open for a
    # moment – OneDrive syncing it, antivirus, or the page reading it.
    # So we try again for up to 10 seconds instead of giving up.
    for attempt in range(40):
        try:
            os.replace(temp, folder / "info.json")
            return
        except PermissionError:
            time.sleep(0.25)
    # Still locked: write it directly (safe enough, the page retries bad reads)
    (folder / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    try:
        temp.unlink()
    except OSError:
        pass


# ---- Keeping lectures in memory ------------------------------------------------
# The page asks for the lecture list every 3 seconds. Reading every info.json
# each time (they hold the whole transcript, ~300 KB each) would slow the
# laptop down as the semester goes on. So we remember each file after reading
# it, and only read it again when the file on disk has changed.
info_cache = {}                       # lecture id -> (file stamp, info)
info_cache_lock = threading.Lock()


def read_info_cached(lecture_id):
    """The lecture's info, from memory if the file hasn't changed. Don't modify the result!"""
    file = LECTURE_FOLDER / lecture_id / "info.json"
    for attempt in range(3):
        try:
            stat = file.stat()
        except OSError:
            return None                # no such lecture (any more)
        stamp = (stat.st_mtime_ns, stat.st_size)
        with info_cache_lock:
            cached = info_cache.get(lecture_id)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            info = json.loads(file.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            time.sleep(0.05)           # being written right now – try again in a moment
            continue
        with info_cache_lock:
            info_cache[lecture_id] = (stamp, info)
        return info
    return None


def load_info(lecture_id):
    """A lecture's info that you may change and then save_info()."""
    info = read_info_cached(lecture_id)
    return copy.deepcopy(info) if info is not None else None


def all_lectures():
    """Every lecture, newest first. (Shallow copies: read them, or change a
    top-level value and save_info() it – don't change lists inside them.)"""
    lectures = []
    for folder in LECTURE_FOLDER.iterdir():
        if folder.name in delete_later or not folder.is_dir():     # being deleted – hide it
            continue
        info = read_info_cached(folder.name)
        if info:
            lectures.append(dict(info))
    lectures.sort(key=lambda x: x["created"], reverse=True)   # newest first
    return lectures


# =============================================================================
#  BACKGROUND WORKER – makes transcripts + summaries one at a time
# =============================================================================
#  Transcribing takes minutes, so we don't make the phone wait.
#  New recordings go into a queue (a waiting line), and this worker
#  handles them one by one in the background.

# =============================================================================
#  TIME ESTIMATES  ("45% · about 3 min left")
# =============================================================================
#  "speed" = seconds of work per second of audio.
#    0.35 means a 60-minute lecture takes about 21 minutes.
#  We start with a guess, then measure the real speed after every lecture,
#  so estimates get more accurate the more you use it.

DEFAULT_SPEED = 0.35     # first guess for a normal laptop processor
LOADING_TIME = 15        # seconds to load Whisper before it starts listening
live = {}                # progress of the lecture being worked on right now


def get_speed():
    try:
        return json.loads(SPEED_FILE.read_text())["speed"]
    except Exception:
        return DEFAULT_SPEED


def remember_speed(seconds_taken, audio_seconds):
    if audio_seconds < 30:          # too short to measure properly
        return
    measured = seconds_taken / audio_seconds
    if measured < 0.005:            # impossibly fast – something odd, ignore it
        return
    old = get_speed()
    # First real measurement replaces the guess; after that, blend old and new
    new = measured if not SPEED_FILE.exists() else (old + measured) / 2
    SPEED_FILE.write_text(json.dumps({"speed": round(new, 4)}))
    print(f"   This laptop's speed: {new:.2f} (1 hour of audio = about {new * 60:.0f} min of work)")


def estimates():
    """
    For every unfinished lecture, works out:
        progress  0-100 (only for the one being worked on)
        eta       seconds until its summary is ready
    Lectures wait in line, so each one's time includes the ones before it.
    """
    speed = get_speed()
    result = {}
    seconds_ahead = 0    # work that has to happen before the next lecture in line

    # 1. The lecture being worked on right now
    current = live.get("id")
    if current:
        fraction = live.get("fraction", 0)
        if live.get("stage") == "summarizing":
            left = 5
        elif fraction >= 0.03 and live.get("listening_since"):
            # Real measurement: if 10% took 1 minute, the other 90% takes ~9 minutes
            spent = time.time() - live["listening_since"]
            left = spent / fraction * (1 - fraction) + 5
        else:
            # Not enough progress yet to measure – use the laptop's usual speed
            spent = time.time() - live["started"]
            left = max(LOADING_TIME + (live.get("duration") or 0) * speed - spent, 10)
        result[current] = {"progress": round(fraction * 100), "eta": round(left)}
        seconds_ahead = left

    # 2. Lectures waiting in line (ids start with the upload time, so sorting = queue order)
    waiting = sorted(info["id"] for info in all_lectures() if info["status"] == "waiting")
    for lecture_id in waiting:
        info = load_info(lecture_id)
        duration = (info.get("duration") or 0) if info else 0
        if duration <= 0:
            result[lecture_id] = {"progress": 0, "eta": None}   # unknown length
            continue
        seconds_ahead += LOADING_TIME + duration * speed + 5
        result[lecture_id] = {"progress": 0, "eta": round(seconds_ahead)}
    return result


class LectureDeleted(Exception):
    """Raised to stop transcribing a lecture that was deleted half-way."""


work_queue = queue.Queue()
now_processing = None    # id of the lecture the worker is busy with
delete_later = set()     # deleted while being processed – remove when the worker is done


def worker():
    global now_processing
    while True:
        lecture_id = work_queue.get()          # waits here until there is work
        info = load_info(lecture_id)
        if info is None:                       # deleted while it was waiting in the queue
            work_queue.task_done()
            continue
        now_processing = lecture_id
        live.clear()
        live.update({"id": lecture_id, "fraction": 0, "stage": "transcribing",
                     "started": time.time(), "duration": (info.get("duration") or 0)})

        def on_progress(fraction):
            if lecture_id in delete_later:          # you deleted it – stop now, don't waste time
                raise LectureDeleted()
            if "listening_since" not in live:       # Whisper is loaded and has started
                live["listening_since"] = time.time()
            live["fraction"] = fraction

        try:
            info["status"] = "transcribing"
            save_info(info)

            # STEP 2: speech -> text (Whisper), in the language chosen for this lecture
            language = LANGUAGES.get(info.get("language", "auto"))
            subject = info.get("subject", "")
            pieces = summarizer.transcribe_audio(info["audio_path"], WHISPER_MODEL, language, on_progress,
                                                 vocabulary=corrections.words_to_expect(subject))
            # Mistakes you corrected before (in this subject) are fixed automatically
            pieces, info["auto_fixed"] = corrections.apply(subject, pieces)
            if info["auto_fixed"]:
                print(f"   Fixed {info['auto_fixed']} word(s) you corrected in earlier lectures")
            if live.get("listening_since"):
                remember_speed(time.time() - live["listening_since"], (info.get("duration") or 0))

            live["stage"] = "summarizing"
            info["status"] = "summarizing"
            save_info(info)

            # STEP 3: text -> summary, topics, flashcards
            make_summary(info, pieces)
            info["status"] = "done"

            # Free up space automatically, if you turned that on
            if get_settings().get("auto_delete_audio"):
                remove_audio(info)
            elif get_settings().get("shrink_videos") and media_kind(info) == "video" \
                    and lecture_id not in delete_later:
                live["stage"] = "saving space"
                save_info(info)             # the summary is safe before we touch the video
                shrink_video(info)

        except LectureDeleted:
            print("\n   Stopped – the lecture was deleted.")
        except Exception as error:             # something went wrong – show it
            info["status"] = "error"
            info["error"] = str(error)
            print("Error while processing", lecture_id, ":", error)

        try:
            save_info(info)
        except Exception as error:             # never let one lecture stop all the others
            print("Couldn't save", lecture_id, ":", error)
        now_processing = None
        live.clear()
        if lecture_id in delete_later:         # someone pressed Delete while we were working
            remove_lecture_folder(lecture_id)
            delete_later.discard(lecture_id)
        work_queue.task_done()


def make_summary(info, pieces):
    """Runs the summary on a transcript and stores everything in the lecture's info."""
    how_many = SUMMARY_SENTENCES
    if info.get("kind") == "document" and how_many is None:
        # slides/pages instead of minutes: about one point per 3 slides (8 to 25)
        how_many = max(8, min(25, round((pieces[-1][0] if pieces else 0) / 3)))
    result = summarizer.summarize(pieces, how_many_sentences=how_many)
    info["transcript"] = [[t, text] for t, text in pieces]
    info["keywords"] = result["keywords"]
    info["summary"] = [[t, s] for t, s in result["summary"]]
    info["flagged"] = [[t, s] for t, s in result["flagged"]]
    info["sections"] = [{"start": sec["start"], "name": sec["name"],
                         "points": [[t, s] for t, s in sec["points"]]} for sec in result["sections"]]
    # Flashcards: the summary engine only SUGGESTS cards. A card joins your quiz
    # ("flashcards") only after you keep it, edit it or make it yourself, so
    # every card you study has been checked by you. Your cards are never
    # touched when the summary is made again.
    if info.get("cards_format") != 2:          # lectures from before this change
        info["flashcards"] = []
        info["cards_format"] = 2
    info.setdefault("flashcards", [])
    info.setdefault("hidden_cards", [])
    taken = {card["question"].lower() for card in info["flashcards"]}
    hidden = {q.lower() for q in info["hidden_cards"]}
    info["suggested_cards"] = [card for card in result["flashcards"]
                               if card["question"].lower() not in taken | hidden]
    # Added with "put all its flashcards in my quiz straight away" (only the first time)
    if info.pop("keep_cards", False):
        info["flashcards"] = sorted(info["flashcards"] + info["suggested_cards"], key=lambda c: c["time"])
        info["suggested_cards"] = []
    info.setdefault("starred", [])
    info.setdefault("not_useful", [])
    info["ranker"] = result["ranker"]          # which trained model chose these points (None = TextRank)
    info["summary_version"] = SUMMARY_VERSION
    info["updated"] = time.time()      # the phone sees this changed and downloads the new notes
    write_note_files(info)


def write_note_files(info):
    """Saves notes.md + transcript.txt in the lecture's folder (handy to open on the laptop)."""
    folder = LECTURE_FOLDER / info["id"]
    if not folder.exists() or "transcript" not in info:
        return
    result = {"keywords": info["keywords"], "summary": info["summary"],
              "flagged": info["flagged"], "sections": info.get("sections", []),
              "flashcards": info.get("flashcards", [])}
    unit = info.get("unit", "")
    summarizer.save_transcript(folder / "transcript.txt", info["transcript"], unit)
    summarizer.save_notes(folder / "notes.md", info["title"], result, unit)


VIDEO_TYPES = {"MP4", "MOV", "MKV", "AVI", "M4V", "WMV"}


def media_kind(info):
    """Which shelf of the subject it goes on: recording / video / slides / document"""
    if info.get("kind") == "document":
        return "slides" if info.get("file_type") == "PPTX" else "document"
    file_type = info.get("file_type") or Path(info.get("audio_path") or "x").suffix[1:].upper()
    return "video" if file_type in VIDEO_TYPES else "recording"


def has_audio(info):
    return bool(info.get("audio_path")) and Path(info["audio_path"]).exists()


def remove_audio(info):
    """Deletes only the recording – the transcript and notes stay."""
    if has_audio(info):
        Path(info["audio_path"]).unlink()
    info["audio_deleted"] = True


SETTING_DEFAULTS = {
    "auto_delete_audio": False,   # delete recordings once the summary is made
    "shrink_videos": True,        # keep only the sound of videos (saves ~95% space)
}


def get_settings():
    settings = dict(SETTING_DEFAULTS)
    try:
        settings.update(json.loads(SETTINGS_FILE.read_text()))
    except Exception:
        pass
    return settings


shrinking = set()                 # lecture ids whose video is being shrunk right now


def shrink_video(info):
    """
    A finished lecture's VIDEO -> a small audio file (only the sound is ever
    needed). Returns the MB saved (0 if it's not a video or something failed –
    then the video is simply kept).
    """
    if media_kind(info) != "video" or not has_audio(info) or info["audio_path"].endswith(".ogg"):
        return 0
    video = Path(info["audio_path"])
    sound = video.with_name("audio.ogg")
    shrinking.add(info["id"])
    try:
        summarizer.shrink_to_audio(video, sound)
        # Safety check before deleting anything: same length, not empty
        before = summarizer.audio_length_seconds(str(video))
        after = summarizer.audio_length_seconds(str(sound))
        if sound.stat().st_size == 0 or abs(before - after) > 2:
            raise ValueError(f"length changed ({before:.0f}s -> {after:.0f}s)")
        saved = (video.stat().st_size - sound.stat().st_size) / 1024 / 1024
        info["audio_path"] = str(sound)
        info["video_shrunk"] = True
        save_info(info)                 # save first, THEN delete the video
        video.unlink()
        print(f"Kept only the sound of '{info['title']}' – saved {saved:.0f} MB")
        return saved
    except Exception as error:
        print(f"Couldn't shrink the video of '{info.get('title')}' (kept it): {error}")
        try:
            sound.unlink()
        except OSError:
            pass
        return 0
    finally:
        shrinking.discard(info["id"])
        if info["id"] in delete_later and info["id"] != now_processing:   # deleted while shrinking
            remove_lecture_folder(info["id"])
            delete_later.discard(info["id"])


def remove_lecture_folder(lecture_id):
    """Deletes the lecture's folder: audio, notes, transcript – everything."""
    shutil.rmtree(LECTURE_FOLDER / lecture_id, ignore_errors=True)


# =============================================================================
#  WEB ADDRESSES (the phone and laptop talk to these)
# =============================================================================

# =============================================================================
#  SECURITY: only YOUR devices can use the app
# =============================================================================
#  - The laptop itself (localhost) is always allowed.
#  - A phone must be PAIRED once: Settings -> "Pair a phone" shows a 6-digit code,
#    you type it in the phone app, and the phone gets its own secret key.
#  - Every request from the phone must carry that key. No key / wrong key = refused.
#  - We only store a fingerprint (SHA-256 hash) of each key, never the key itself,
#    so even someone reading paired_devices.json can't use it.
#  - The code works once, for 5 minutes, and is cancelled after 5 wrong tries.

PAIRING_MINUTES = 5
PAIRING_TRIES = 5
pairing = {"code": None, "expires": 0, "tries": 0}
devices_lock = threading.Lock()
last_seen = {}            # device id -> time it last talked to us (kept in memory)


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()


def load_devices():
    try:
        return json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_devices(devices):
    DEVICES_FILE.write_text(json.dumps(devices, indent=2), encoding="utf-8")


def device_for_key(key):
    """The paired device that owns this key, or None."""
    if not key:
        return None
    wanted = fingerprint(key)
    for device in load_devices():
        if hmac.compare_digest(device["key_hash"], wanted):   # compare safely (no timing leaks)
            return device
    return None


def is_this_laptop():
    return request.remote_addr in ("127.0.0.1", "::1")


@app.before_request
def check_access():
    """Runs before EVERY request: lets in the laptop and paired phones only."""
    if is_this_laptop():
        return None
    if request.path in ("/api/hello", "/api/pair"):          # needed to find + pair the laptop
        return None
    if not request.path.startswith("/api/"):
        return "Lecture Notes only opens on the laptop itself.", 403
    device = device_for_key(request.headers.get("X-Lecture-Key", ""))
    if device is None:
        return jsonify({"ok": False, "not_paired": True,
                        "message": "This device isn't paired. On the laptop: Settings -> Pair a phone."}), 401
    last_seen[device["id"]] = time.time()
    return None


@app.route("/api/hello")
def hello():
    """'Is this the Lecture app, and am I paired?' (open to everyone, reveals nothing else)"""
    paired = is_this_laptop() or device_for_key(request.headers.get("X-Lecture-Key", "")) is not None
    return jsonify({"app": "lecture-notes", "paired": paired})


@app.route("/api/pair/new", methods=["POST"])
def new_pairing_code():
    """Laptop only: make a new 6-digit code for pairing a phone."""
    if not is_this_laptop():
        return jsonify({"ok": False}), 403
    pairing.update({"code": f"{secrets.randbelow(1_000_000):06d}",
                    "expires": time.time() + PAIRING_MINUTES * 60, "tries": 0})
    return jsonify({"code": pairing["code"], "expires_in": PAIRING_MINUTES * 60})


@app.route("/api/pair", methods=["POST"])
def pair_device():
    """The phone sends {"code": "123456", "name": "Galaxy A54"} and gets its secret key."""
    data = request.get_json(silent=True) or {}
    with devices_lock:
        if not pairing["code"] or time.time() > pairing["expires"]:
            return jsonify({"ok": False, "message": "No pairing code is active. On the laptop: "
                                                    "Settings -> Pair a phone, then try again."}), 400
        pairing["tries"] += 1
        if pairing["tries"] > PAIRING_TRIES:
            pairing["code"] = None
            return jsonify({"ok": False, "message": "Too many wrong codes. Make a new code on the laptop."}), 429
        if not hmac.compare_digest(str(data.get("code", "")).strip(), pairing["code"]):
            left = PAIRING_TRIES - pairing["tries"]
            return jsonify({"ok": False, "message": f"Wrong code. {left} tries left."}), 403

        key = secrets.token_urlsafe(32)              # the phone's secret key (256 bits)
        devices = load_devices()
        device = {"id": secrets.token_hex(4), "name": str(data.get("name", "Phone"))[:40] or "Phone",
                  "paired": time.time(), "key_hash": fingerprint(key)}
        devices.append(device)
        save_devices(devices)
        pairing["code"] = None                       # a code works only once
    print("Paired a new device:", device["name"])
    return jsonify({"ok": True, "key": key, "device_id": device["id"]})


@app.route("/api/devices")
def list_devices():
    """Laptop only: the paired phones (for Settings)."""
    if not is_this_laptop():
        return jsonify({"ok": False}), 403
    active = pairing["code"] if pairing["code"] and time.time() < pairing["expires"] else None
    return jsonify({
        "devices": [{"id": d["id"], "name": d["name"], "paired": d["paired"],
                     "last_seen": last_seen.get(d["id"], 0)} for d in load_devices()],
        "pairing_code": active,
        "pairing_expires_in": round(pairing["expires"] - time.time()) if active else 0,
    })


@app.route("/api/devices/<device_id>/remove", methods=["POST"])
def remove_device(device_id):
    """Laptop only: un-pair a phone (e.g. lost or sold). It's refused from now on."""
    if not is_this_laptop():
        return jsonify({"ok": False}), 403
    with devices_lock:
        save_devices([d for d in load_devices() if d["id"] != device_id])
    return jsonify({"ok": True})


@app.route("/api/info")
def app_info():
    """For the Settings page: the address the phone uses + when it was last seen."""
    return jsonify({"address": laptop_ip_address(), "port": PORT,
                    "phone_last_seen": max(last_seen.values(), default=0),
                    "whisper_model": WHISPER_MODEL})


@app.route("/api/subjects")
def subjects_list():
    """Every subject with its numbers (for the Subjects and Quiz pages)."""
    groups = {}
    for info in all_lectures():
        if info["status"] != "done":
            continue
        name = info.get("subject") or "__none__"
        group = groups.setdefault(name, {"name": name, "lectures": 0, "minutes": 0.0, "last": 0})
        group["lectures"] += 1
        group["minutes"] += (info.get("duration") or 0) / 60
        group["last"] = max(group["last"], info["created"])
    result = []
    for name, group in groups.items():
        group["minutes"] = round(group["minutes"])
        group["quiz"] = quiz_counts(all_cards(name))
        result.append(group)
    result.sort(key=lambda g: (g["name"] == "__none__", g["name"].lower()))
    return jsonify({"subjects": result})


@app.route("/")
def home():
    """The page you see."""
    return render_template("index.html")


@app.route("/api/status")
def status():
    """Who is recording + list of all lectures (the page asks every few seconds)."""
    lectures = []
    times = estimates()
    for info in all_lectures():
        estimate = times.get(info["id"], {})
        lectures.append({
            "id": info["id"], "title": info["title"], "created": info["created"],
            "device": info["device"], "status": info["status"],
            "subject": info.get("subject", ""),
            "language": info.get("language", "auto"),
            "has_audio": has_audio(info),
            "updated": info.get("updated", 0),            # changes when notes are edited
            "duration": (info.get("duration") or 0),          # length of the recording (seconds)
            "unit": info.get("unit", ""),                 # "Slide"/"Page"/"Part" for documents
            "units": info.get("units", 0), "file_type": info.get("file_type", ""),
            "progress": estimate.get("progress"),         # 0-100 while being worked on
            "eta": estimate.get("eta"),                   # seconds until the summary is ready
        })
    return jsonify({"recording_device": current_recorder(), "lectures": lectures})


@app.route("/api/start", methods=["POST"])
def start_recording():
    """A device asks: 'Can I start recording?'"""
    device = request.json.get("device", "Unknown device")
    with recorder_lock:
        busy = current_recorder()
        if busy and busy != device:
            return jsonify({"ok": False, "message": f"{busy} is already recording"}), 409
        recorder["device"] = device
        recorder["since"] = time.time()
    return jsonify({"ok": True})


@app.route("/api/cancel", methods=["POST"])
def cancel_recording():
    """A device stopped without saving – free the lock."""
    device = request.json.get("device")
    with recorder_lock:
        if current_recorder() == device:
            recorder["device"] = None
    return jsonify({"ok": True})


@app.route("/api/upload", methods=["POST"])
def upload():
    """Receives a recording, saves it, and puts it in the work queue."""
    audio = request.files.get("audio")
    if audio is None:
        return jsonify({"ok": False, "message": "No audio received"}), 400
    if document_reader.is_document(audio.filename or ""):
        return upload_document(audio)          # slides / PDF / Word – no Whisper needed

    device = request.form.get("device", "Unknown device")
    title = request.form.get("title", "").strip()      # empty -> named below, once we know when
    subject = request.form.get("subject", "").strip()
    language = request.form.get("language", "auto")
    if language not in LANGUAGES:
        language = "auto"

    # Make a folder for this lecture and save the audio file in it
    lecture_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    folder = LECTURE_FOLDER / lecture_id
    folder.mkdir()
    extension = Path(audio.filename or "audio.webm").suffix or ".webm"
    audio_path = folder / ("audio" + extension)
    audio.save(audio_path)
    duration = summarizer.audio_length_seconds(audio_path)   # used for the time estimate

    # When was it recorded? Uploaded files (e.g. from the phone's voice recorder
    # while the laptop was off) send their real date; live recordings use "now".
    try:
        recorded = float(request.form.get("recorded") or time.time())
    except ValueError:
        recorded = time.time()
    if not title:
        # No name typed: "Database – 3 Dec, 16:00" (the time it was RECORDED, not sent)
        title = f"{subject or 'Lecture'} – " + time.strftime("%d %b, %H:%M", time.localtime(recorded)).lstrip("0")

    info = {
        "id": lecture_id, "title": title, "device": device,
        "created": recorded, "status": "waiting", "duration": duration,
        "subject": subject, "language": language,
        "audio_path": str(audio_path),
        "file_type": extension[1:].upper(),            # MP4, M4A, WEBM...
        "keep_cards": request.form.get("keep_cards") == "1",
    }
    save_info(info)
    work_queue.put(lecture_id)

    # Recording finished, so another device may record now
    with recorder_lock:
        if current_recorder() == device:
            recorder["device"] = None

    return jsonify({"ok": True, "id": lecture_id})


def upload_document(file):
    """
    Slides (.pptx), PDF or Word (.docx): the text is already inside the file, so
    it's read straight away and gets a summary, topics and suggested flashcards
    just like a recorded lecture – only "Slide 12" instead of "12:30".
    """
    title = request.form.get("title", "").strip() or Path(file.filename).stem
    subject = request.form.get("subject", "").strip()
    lecture_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    folder = LECTURE_FOLDER / lecture_id
    folder.mkdir()
    path = folder / ("document" + Path(file.filename).suffix.lower())
    file.save(path)
    try:
        unit, pieces = document_reader.read_document(path)
    except document_reader.DocumentProblem as problem:
        remove_lecture_folder(lecture_id)
        return jsonify({"ok": False, "message": str(problem)}), 400
    except ImportError:
        remove_lecture_folder(lecture_id)
        return jsonify({"ok": False, "message": "Reading documents needs 3 small libraries. Close the app, "
                        "delete the file '.installed-v2' in the app folder and start the app again."}), 500
    except Exception as error:
        remove_lecture_folder(lecture_id)
        return jsonify({"ok": False, "message": f"Couldn't read this file ({error})."}), 400

    info = {"id": lecture_id, "title": title, "device": "file", "created": time.time(),
            "status": "done", "duration": 0, "subject": subject, "language": "auto",
            "kind": "document", "unit": unit, "file_type": path.suffix[1:].upper(),
            "units": int(pieces[-1][0]), "keep_cards": request.form.get("keep_cards") == "1"}
    make_summary(info, pieces)
    save_info(info)
    print(f"Read {path.suffix} file: {title} ({info['units']} {unit.lower()}s)")
    return jsonify({"ok": True, "id": lecture_id, "document": True})


@app.route("/api/lecture/<lecture_id>/delete", methods=["POST"])
def delete_lecture(lecture_id):
    """Deletes a lecture (recording + transcript + summary) for good."""
    if not lecture_id.replace("-", "").isalnum():     # safety: only normal ids
        return jsonify({"ok": False}), 400
    if not (LECTURE_FOLDER / lecture_id).exists():
        return jsonify({"ok": True})                  # already gone – that's fine

    if lecture_id == now_processing or lecture_id in shrinking:
        # Whisper (or the video shrinker) is still reading the file, so Windows won't let us delete it yet.
        # Hide it now and delete it as soon as the worker finishes.
        delete_later.add(lecture_id)
    else:
        remove_lecture_folder(lecture_id)
    print("Deleted lecture", lecture_id)
    return jsonify({"ok": True})


@app.route("/api/lecture/<lecture_id>")
def get_lecture(lecture_id):
    """Sends the full notes + transcript of one lecture."""
    if not lecture_id.replace("-", "").isalnum():     # safety: only normal ids
        return jsonify({"ok": False}), 400
    info = load_info(lecture_id)
    if info is None or lecture_id in delete_later:
        return jsonify({"ok": False, "message": "Not found"}), 404
    info["has_audio"] = has_audio(info)
    info.pop("audio_path", None)
    estimate = estimates().get(lecture_id, {})
    info["progress"] = estimate.get("progress")
    info["eta"] = estimate.get("eta")
    return jsonify(info)


def valid_id(lecture_id):
    return lecture_id.replace("-", "").isalnum()


def finished_lecture(lecture_id):
    """Loads a lecture that is finished (so it's safe to change). None if not."""
    if not valid_id(lecture_id) or lecture_id in delete_later:
        return None
    info = load_info(lecture_id)
    if info is None or info["status"] != "done":
        return None
    return info


def send_lecture(info):
    """Answer with the lecture (same format as GET /api/lecture/<id>)."""
    info = dict(info)
    info["has_audio"] = has_audio(info)
    info.pop("audio_path", None)
    return jsonify(info)


# ---- RENAME / CHANGE SUBJECT -------------------------------------------------

@app.route("/api/lecture/<lecture_id>/update", methods=["POST"])
def update_lecture(lecture_id):
    """Change the title and/or subject.  Body: {"title": "...", "subject": "..."}"""
    if not valid_id(lecture_id):
        return jsonify({"ok": False}), 400
    info = load_info(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Not found"}), 404
    data = request.get_json(silent=True) or {}
    if "title" in data and str(data["title"]).strip():
        info["title"] = str(data["title"]).strip()[:150]
    if "subject" in data:
        info["subject"] = str(data["subject"]).strip()[:60]
    info["updated"] = time.time()
    save_info(info)
    write_note_files(info)
    return send_lecture(info)


# ---- HIGHLIGHTS (your own stars) ---------------------------------------------

@app.route("/api/lecture/<lecture_id>/star", methods=["POST"])
def star_sentence(lecture_id):
    """Star or un-star a sentence.  Body: {"time": 12.5, "text": "the sentence"}"""
    info = finished_lecture(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Lecture not ready"}), 404
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    if not text:
        return jsonify({"ok": False}), 400
    starred = info.setdefault("starred", [])
    existing = [item for item in starred if item[1] == text]
    if existing:
        starred.remove(existing[0])                     # already starred -> un-star
    else:
        starred.append([float(data.get("time", 0)), text])
        starred.sort(key=lambda item: item[0])          # keep them in lecture order
    info["updated"] = time.time()
    save_info(info)
    return send_lecture(info)


@app.route("/api/lecture/<lecture_id>/not_useful", methods=["POST"])
def mark_not_useful(lecture_id):
    """Mark or un-mark a summary point as not useful (teaches train.py what to leave out).
    Body: {"time": 12.5, "text": "the sentence"}"""
    info = finished_lecture(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Lecture not ready"}), 404
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    if not text:
        return jsonify({"ok": False}), 400
    marked = info.setdefault("not_useful", [])
    existing = [item for item in marked if item[1] == text]
    if existing:
        marked.remove(existing[0])
    else:
        marked.append([float(data.get("time", 0)), text])
        marked.sort(key=lambda item: item[0])
    info["updated"] = time.time()
    save_info(info)
    return send_lecture(info)


# ---- FIX A WHISPER MISTAKE ---------------------------------------------------

@app.route("/api/lecture/<lecture_id>/edit_line", methods=["POST"])
def edit_line(lecture_id):
    """
    Change one line of the transcript.  Body: {"index": 5, "text": "corrected words"}
    (empty text removes the line). The summary, topics and flashcards are then
    made again from the corrected transcript – that only takes a second.
    """
    info = finished_lecture(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Lecture not ready"}), 404
    data = request.get_json(silent=True) or {}
    try:
        index = int(data["index"])
        line = info["transcript"][index]
    except (KeyError, ValueError, IndexError, TypeError):
        return jsonify({"ok": False, "message": "No such line"}), 400

    new_text = str(data.get("text", "")).strip()
    old_text = line[1]
    if new_text:
        line[1] = new_text
    else:
        info["transcript"].pop(index)

    # Learn from the fix: remember it for this subject, and fix the same
    # mistake in the rest of this lecture straight away
    fixes = corrections.find_fixes(old_text, new_text) if new_text else []
    fixed_elsewhere = 0
    if fixes:
        corrections.learn(info.get("subject", ""), fixes)
        book = {wrong: {"right": right, "times": 1} for wrong, right in fixes}
        for other in info["transcript"]:
            other[1], count = corrections.fix_text(other[1], book)
            fixed_elsewhere += count

    # Keep a star on the edited sentence
    for item in info.get("starred", []):
        if item[1] == old_text and new_text:
            item[1] = new_text

    make_summary(info, [(t, text) for t, text in info["transcript"]])
    save_info(info)
    reply = send_lecture(info).get_json()
    reply["learned"] = [{"wrong": w, "right": r} for w, r in fixes]
    reply["fixed_elsewhere"] = fixed_elsewhere
    return jsonify(reply)


@app.route("/api/corrections")
def list_corrections():
    """Everything learned, per subject (for Settings)."""
    return jsonify(corrections.load())


@app.route("/api/corrections/remove", methods=["POST"])
def remove_correction():
    """Body: {"subject": "project management", "wrong": "lower stick"}"""
    data = request.get_json(silent=True) or {}
    corrections.remove(str(data.get("subject", "")), str(data.get("wrong", "")))
    return jsonify(corrections.load())


# ---- YOUR FLASHCARDS ----------------------------------------------------------

@app.route("/api/lecture/<lecture_id>/cards", methods=["POST"])
def change_cards(lecture_id):
    """
    Body: {"action": "save", "question": "...", "answer": "...", "time": 12.5,
           "old_question": "..."}   -> add a card, keep a suggested one, or edit one
          {"action": "hide",   "question": "..."}  -> throw away a suggested card
          {"action": "delete", "question": "..."}  -> remove one of your cards
    """
    info = finished_lecture(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Lecture not ready"}), 404
    data = request.get_json(silent=True) or {}
    action = data.get("action")
    question = str(data.get("question", "")).strip()[:300]
    answer = str(data.get("answer", "")).strip()[:1000]
    old = str(data.get("old_question", "")).strip().lower()
    mine = info.setdefault("flashcards", [])
    info["cards_format"] = 2
    suggested = info.setdefault("suggested_cards", [])

    def without(cards, q):
        return [card for card in cards if card["question"].lower() != q]

    if action == "save":
        if not question or not answer:
            return jsonify({"ok": False, "message": "A card needs a question and an answer."}), 400
        try:
            card_time = float(data.get("time", 0))
        except (TypeError, ValueError):
            card_time = 0.0
        mine = without(without(mine, old), question.lower())     # editing replaces the old card
        mine.append({"time": card_time, "question": question, "answer": answer})
        mine.sort(key=lambda card: card["time"])                  # lecture order
        info["flashcards"] = mine
        info["suggested_cards"] = without(without(suggested, old), question.lower())
    elif action == "hide":
        info["suggested_cards"] = without(suggested, question.lower())
        info.setdefault("hidden_cards", []).append(question)
    elif action == "delete":
        info["flashcards"] = without(mine, question.lower())
    else:
        return jsonify({"ok": False}), 400

    info["updated"] = time.time()      # the phone downloads the new cards
    write_note_files(info)
    save_info(info)
    return send_lecture(info)


# ---- DO IT AGAIN IN ANOTHER LANGUAGE -----------------------------------------

@app.route("/api/lecture/<lecture_id>/redo", methods=["POST"])
def redo_lecture(lecture_id):
    """Listen to the recording again.  Body: {"language": "auto" | "en" | "ms"}"""
    if not valid_id(lecture_id):
        return jsonify({"ok": False}), 400
    info = load_info(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Not found"}), 404
    if not has_audio(info):
        return jsonify({"ok": False, "message": "The recording was deleted to save space, "
                                                "so it can't be listened to again."}), 409
    if info["status"] in ("waiting", "transcribing", "summarizing"):
        return jsonify({"ok": False, "message": "It's already being worked on."}), 409
    if lecture_id in shrinking:
        return jsonify({"ok": False, "message": "Its video is being made smaller right now – try again in a minute."}), 409
    language = (request.get_json(silent=True) or {}).get("language", "auto")
    info["language"] = language if language in LANGUAGES else "auto"
    info["status"] = "waiting"
    info.pop("error", None)
    save_info(info)
    work_queue.put(lecture_id)
    return jsonify({"ok": True})


# ---- FREE UP SPACE -----------------------------------------------------------

@app.route("/api/lecture/<lecture_id>/delete_audio", methods=["POST"])
def delete_audio(lecture_id):
    """Delete only the recording, keep the notes."""
    info = finished_lecture(lecture_id)
    if info is None:
        return jsonify({"ok": False, "message": "Lecture not ready"}), 404
    remove_audio(info)
    info["updated"] = time.time()
    save_info(info)
    return send_lecture(info)


@app.route("/api/storage")
def storage():
    """How much space the recordings use + the auto-delete setting."""
    total = 0
    count = 0
    for info in all_lectures():
        if has_audio(info):
            total += Path(info["audio_path"]).stat().st_size
            count += 1
    videos = [i for i in all_lectures() if i["status"] == "done" and media_kind(i) == "video"
              and has_audio(i) and not i["audio_path"].endswith(".ogg")]
    settings = get_settings()
    return jsonify({"audio_mb": round(total / 1024 / 1024, 1), "recordings": count,
                    "videos": len(videos), "shrinking": len(shrinking),
                    "videos_mb": round(sum(Path(i["audio_path"]).stat().st_size for i in videos) / 1024 / 1024),
                    "auto_delete_audio": bool(settings.get("auto_delete_audio")),
                    "shrink_videos": bool(settings.get("shrink_videos"))})


@app.route("/api/storage/shrink", methods=["POST"])
def shrink_all_videos():
    """Keep only the sound of every finished video (runs in the background)."""
    todo = [i["id"] for i in all_lectures() if i["status"] == "done" and media_kind(i) == "video"
            and has_audio(i) and not i["audio_path"].endswith(".ogg") and i["id"] not in shrinking]

    def run():
        for lecture_id in todo:
            info = finished_lecture(lecture_id)
            if info and now_processing != lecture_id:
                shrink_video(info)
    threading.Thread(target=run, daemon=True).start()
    return jsonify({"ok": True, "videos": len(todo)})


@app.route("/api/storage/free", methods=["POST"])
def free_space():
    """Delete the recordings of ALL finished lectures (notes are kept)."""
    freed = 0
    for info in all_lectures():
        if info["status"] == "done" and has_audio(info) and info["id"] not in shrinking:
            freed += Path(info["audio_path"]).stat().st_size
            remove_audio(info)
            info["updated"] = time.time()
            save_info(info)
    return jsonify({"ok": True, "freed_mb": round(freed / 1024 / 1024, 1)})


@app.route("/api/settings", methods=["POST"])
def change_settings():
    """Body: {"auto_delete_audio": true/false}"""
    settings = get_settings()
    data = request.get_json(silent=True) or {}
    for key in SETTING_DEFAULTS:
        if key in data:
            settings[key] = bool(data[key])
    SETTINGS_FILE.write_text(json.dumps(settings))
    return jsonify(settings)


# ---- BACKUP & RESTORE ------------------------------------------------------------
#  A backup is one .zip with all your notes, transcripts, flashcards, quiz
#  progress, slides/PDFs and learned corrections – everything except the big
#  recordings/videos (and the paired-phone keys, which must never leave this laptop).

BACKUP_FILES = {"quiz_progress.json": QUIZ_FILE, "corrections.json": corrections.CORRECTIONS_FILE,
                "settings.json": SETTINGS_FILE}
LECTURE_FILE = re.compile(r"^lectures/([A-Za-z0-9-]{1,64})/(info\.json|notes\.md|transcript\.txt|document\.(?:pptx|pdf|docx))$")


@app.route("/api/backup")
def make_backup():
    import io
    import zipfile
    memory = io.BytesIO()
    count = 0
    with zipfile.ZipFile(memory, "w", zipfile.ZIP_DEFLATED) as backup:
        for info in all_lectures():
            if info["status"] != "done":           # unfinished ones still need their recording
                continue
            folder = LECTURE_FOLDER / info["id"]
            for file in folder.iterdir():
                if LECTURE_FILE.match(f"lectures/{info['id']}/{file.name}"):
                    backup.write(file, f"lectures/{info['id']}/{file.name}")
            count += 1
        for name, path in BACKUP_FILES.items():
            if path.exists():
                backup.write(path, name)
        backup.writestr("backup_info.json", json.dumps({"app": "Lecture Notes", "made": time.time(),
                                                        "lectures": count}))
    memory.seek(0)
    name = time.strftime("LectureNotes-backup-%Y-%m-%d.zip")
    return send_file(memory, mimetype="application/zip", as_attachment=True, download_name=name)


@app.route("/api/restore", methods=["POST"])
def restore_backup():
    """
    Puts a backup back. Lectures you already have are left alone (nothing is
    overwritten); quiz progress and learned corrections are merged in.
    Only from this laptop, and only file names a backup can contain – a zip
    with "../" tricks or other files is refused (a classic "zip slip" attack).
    """
    import zipfile
    if not is_this_laptop():
        return jsonify({"ok": False, "message": "Restore only works on the laptop itself."}), 403
    upload = request.files.get("backup")
    if upload is None:
        return jsonify({"ok": False, "message": "No file received"}), 400
    try:
        backup = zipfile.ZipFile(upload.stream)
        names = backup.namelist()
        if "backup_info.json" not in names:
            raise ValueError("this is not a Lecture Notes backup")
        if sum(item.file_size for item in backup.infolist()) > 4 * 1024 ** 3:
            raise ValueError("it's too big to be a backup")       # protects against "zip bombs"
    except Exception as error:
        return jsonify({"ok": False, "message": f"Can't use this file: {error}"}), 400

    added, skipped = set(), set()
    for name in names:
        match = LECTURE_FILE.match(name)
        if not match:
            continue                                   # anything else in the zip is ignored
        lecture_id = match.group(1)
        if lecture_id in skipped:
            continue
        folder = LECTURE_FOLDER / lecture_id
        if folder.exists() and lecture_id not in added:
            skipped.add(lecture_id)                    # you already have this lecture
            continue
        folder.mkdir(exist_ok=True)
        added.add(lecture_id)
        (folder / match.group(2)).write_bytes(backup.read(name))
    for lecture_id in added:                           # recordings aren't in backups
        info = load_info(lecture_id)
        if info:
            info.pop("audio_path", None)
            info["audio_deleted"] = True
            save_info(info)

    def merge(name, path, inner=False):
        if name not in names:
            return
        try:
            theirs = json.loads(backup.read(name))
            ours = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except ValueError:
            return
        for key, value in theirs.items():
            if inner and isinstance(value, dict):
                ours.setdefault(key, {})
                for k, v in value.items():
                    ours[key].setdefault(k, v)
            else:
                ours.setdefault(key, value)           # yours wins if both have it
        path.write_text(json.dumps(ours, indent=2), encoding="utf-8")

    with quiz_lock:
        merge("quiz_progress.json", QUIZ_FILE)
    merge("corrections.json", corrections.CORRECTIONS_FILE, inner=True)
    return jsonify({"ok": True, "added": len(added), "skipped": len(skipped)})


# ---- SEARCH ------------------------------------------------------------------

@app.route("/api/search")
def search():
    """
    /api/search?q=primary key  -> every sentence (in every lecture) that contains
    ALL the words you typed, plus lectures whose title/subject match.
    """
    words = [w for w in request.args.get("q", "").lower().split() if w]
    if not words:
        return jsonify({"results": []})
    results = []
    for info in all_lectures():
        if info["status"] != "done":
            continue
        base = {"id": info["id"], "title": info["title"], "subject": info.get("subject", ""),
                "created": info["created"], "unit": info.get("unit", "")}
        name = (info["title"] + " " + info.get("subject", "")).lower()
        if all(w in name for w in words):
            results.append(dict(base, time=0, text="(lecture title / subject matches)"))
        lines = info.get("transcript", [])
        for i, (t, text) in enumerate(lines):
            here = text.lower()
            if all(w in here for w in words):
                found = text
            else:
                # Whisper splits speech into short lines, so "project | manager" can
                # be cut in two. Also look at this line + the next one together
                # (unless the next line matches on its own – it'll be found next).
                after = lines[i + 1][1] if i + 1 < len(lines) else ""
                both = here + " " + after.lower()
                if not after or all(w in after.lower() for w in words) or not all(w in both for w in words):
                    continue
                if not any(w in here for w in words):
                    continue
                found = text + " " + after
            results.append(dict(base, time=t, text=found))
            if len(results) >= 200:
                return jsonify({"results": results})
    return jsonify({"results": results})


# ---- EXPORT ------------------------------------------------------------------

@app.route("/api/lecture/<lecture_id>/export.md")
def export_markdown(lecture_id):
    """Download the notes as a text file (opens in Notepad, Word, Google Docs...)."""
    info = finished_lecture(lecture_id)
    if info is None:
        return "Not ready", 404
    write_note_files(info)
    text = (LECTURE_FOLDER / lecture_id / "notes.md").read_text(encoding="utf-8")
    if info.get("starred"):
        text += "\n## My highlights\n" + "\n".join(
            f"- [{summarizer.time_label(t, info.get('unit', ''))}] {s}" for t, s in info["starred"]) + "\n"
    safe_name = "".join(c for c in info["title"] if c.isalnum() or c in " -_").strip() or "notes"
    return text, 200, {"Content-Type": "text/markdown; charset=utf-8",
                       "Content-Disposition": f'attachment; filename="{safe_name}.md"'}


@app.route("/print/<lecture_id>")
def print_page(lecture_id):
    """A clean page for printing or 'Save as PDF'."""
    info = finished_lecture(lecture_id)
    if info is None:
        return "Not ready", 404
    return render_template("print.html", lecture=info,
                           time_label=lambda t: summarizer.time_label(t, info.get("unit", "")))


@app.route("/revise")
def revision_sheet():
    """Shows a clear message instead of "Internal Server Error" if something's wrong."""
    if not (Path(__file__).parent / "templates" / "revision.html").exists():
        return ("<h2>revision.html is missing</h2><p>Put <b>revision.html</b> in the <b>templates</b> "
                "folder inside your laptop folder (next to index.html), then try again.</p>"), 500
    try:
        return make_revision_sheet()
    except Exception as error:
        import traceback
        traceback.print_exc()                          # full details in the "keep open" window
        return (f"<h2>Couldn't make the revision sheet</h2><p>{type(error).__name__}: {error}</p>"
                "<p>Send a screenshot of this (and of the 'Lecture Notes - keep open' window).</p>"), 500


def make_revision_sheet():
    """
    /revise?subject=Project Management  ->  ONE printable page to revise a whole
    subject before a test: your flashcards (the ones you don't know yet first),
    the main keywords, and the key points + topics of every lecture.
    """
    subject = request.args.get("subject", "")
    lectures = [i for i in all_lectures() if i["status"] == "done" and subject_matches(i, subject)]
    lectures.sort(key=lambda i: i["created"])            # oldest first, like the course

    # Flashcards: weakest first (box 0 = don't know yet ... box 5 = know well)
    # The same question from two files (e.g. the slides as PPTX and as PDF) is shown
    # once. If you've learned it in either copy, you know it.
    best = {}
    for card in all_cards(subject):
        question = card["question"].strip().lower()
        if question not in best or card["box"] > best[question]["box"]:
            best[question] = card
    # Weakest first (box 0 = don't know yet ... box 5 = know well)
    cards = sorted(best.values(), key=lambda c: (c["box"], c["lecture"], c["time"]))

    # Keywords: a word near the top in many lectures wins
    keyword_score = {}
    for info in lectures:
        words = info.get("keywords") or []
        for rank, word in enumerate(words):
            keyword_score[word] = keyword_score.get(word, 0) + (len(words) - rank)
    keywords = sorted(keyword_score, key=keyword_score.get, reverse=True)[:20]

    # Per lecture: all YOUR highlights + 6 summary points, in lecture order
    parts = []
    for info in lectures:
        unit = info.get("unit", "")
        starred = info.get("starred") or []
        points = [(t, text, True) for t, text in starred]      # always all of yours
        mine = {text for t, text in starred}
        summary = [(t, text) for t, text in (info.get("summary") or []) if text not in mine]
        # 6 summary points spread evenly over the lecture (not just the first 6,
        # which are often "how to log in" admin at the start of class)
        if len(summary) > 6:
            summary = [summary[round(i * (len(summary) - 1) / 5)] for i in range(6)]
        points += [(t, text, False) for t, text in summary]
        points.sort(key=lambda p: p[0])
        parts.append({
            "title": info["title"], "date": time.strftime("%d %b %Y", time.localtime(info["created"])),
            "length": (f"{info.get('units') or 0} {unit.lower()}s" if unit
                       else f"{round((info.get('duration') or 0) / 60)} min"),
            "topics": [sec["name"] for sec in (info.get("sections") or [])] if len(info.get("sections") or []) > 1 else [],
            "points": [(summarizer.time_label(t, unit), text, mine) for t, text, mine in points],
        })

    name = "Lectures without a subject" if subject == "__none__" else (subject or "All subjects")
    return render_template("revision.html", subject=name, lectures=parts, cards=cards,
                           keywords=keywords, made=time.strftime("%d %b %Y"),
                           learned=sum(1 for c in cards if c["box"] >= 3),
                           label=lambda c: summarizer.time_label(c["time"], c.get("unit", "")))


# =============================================================================
#  QUIZ  (flashcards with "spaced repetition")
# =============================================================================
#  Every card sits in a box from 0 to 5:
#     ✓ you knew it      -> move up one box -> you see it again LATER
#     ✗ you didn't know  -> back to box 0   -> you see it again SOON
#  Box:              0    1    2    3    4    5
#  Next time in:  now  1 day 3 days 1 wk 2 wks 1 month
#  So you spend your time on the cards you don't know yet.

WAIT_DAYS = [0, 1, 3, 7, 14, 30]
quiz_lock = threading.Lock()


def load_quiz_progress():
    try:
        return json.loads(QUIZ_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def subject_matches(info, subject):
    """subject "" = everything, "__none__" = lectures without a subject"""
    if not subject:
        return True
    if subject == "__none__":
        return not info.get("subject")
    return info.get("subject", "").lower() == subject.lower()


def all_cards(subject=""):
    """Every flashcard (from finished lectures), with its quiz progress."""
    progress = load_quiz_progress()
    cards = []
    for info in all_lectures():
        if info["status"] != "done" or not subject_matches(info, subject):
            continue
        for card in info.get("flashcards", []):
            key = info["id"] + "|" + card["question"]
            state = progress.get(key, {"box": 0, "due": 0})
            cards.append({"key": key, "question": card["question"], "answer": card["answer"],
                          "time": card.get("time", 0), "lecture_id": info["id"], "lecture": info["title"], "unit": info.get("unit", ""),
                          "subject": info.get("subject", ""), "box": state["box"], "due": state["due"]})
    return cards


def quiz_counts(cards):
    now = time.time()
    return {"total": len(cards),
            "due": sum(1 for c in cards if c["due"] <= now),
            "learned": sum(1 for c in cards if c["box"] >= 3)}


@app.route("/api/quiz")
def quiz():
    """
    /api/quiz?subject=Database  -> up to 20 cards that are due, shuffled,
    plus counts. Add &all=1 to practise every card, even ones not due yet.
    """
    subject = request.args.get("subject", "")
    cards = all_cards(subject)
    now = time.time()
    if request.args.get("all") == "1":
        chosen = cards[:]
    else:
        chosen = [c for c in cards if c["due"] <= now]
    random.shuffle(chosen)
    chosen.sort(key=lambda c: c["box"])          # weakest cards first
    return jsonify({"cards": chosen[:20], "counts": quiz_counts(cards)})


@app.route("/api/quiz/answer", methods=["POST"])
def quiz_answer():
    """Body: {"key": "...", "correct": true/false}"""
    data = request.get_json(silent=True) or {}
    key = str(data.get("key", ""))
    if not key:
        return jsonify({"ok": False}), 400
    with quiz_lock:
        progress = load_quiz_progress()
        state = progress.get(key, {"box": 0, "due": 0})
        box = min(state["box"] + 1, 5) if data.get("correct") else 0
        progress[key] = {"box": box, "due": time.time() + WAIT_DAYS[box] * 86400}
        QUIZ_FILE.write_text(json.dumps(progress), encoding="utf-8")
    return jsonify({"ok": True, "box": box, "next_in_days": WAIT_DAYS[box]})


# =============================================================================
#  SUBJECT OVERVIEW  (everything about one subject on one page)
# =============================================================================

@app.route("/api/subject")
def subject_overview():
    name = request.args.get("name", "")
    lectures = [i for i in all_lectures() if i["status"] == "done" and subject_matches(i, name)]
    lectures.sort(key=lambda i: i["created"])     # oldest first, like a course

    # Keywords across the whole subject: a word high up in many lectures wins
    keyword_score = {}
    for info in lectures:
        keywords = info.get("keywords", [])
        for rank, word in enumerate(keywords):
            keyword_score[word] = keyword_score.get(word, 0) + (len(keywords) - rank)
    keywords = sorted(keyword_score, key=keyword_score.get, reverse=True)[:25]

    def with_lecture(items, info):
        return [{"time": t, "text": s, "lecture_id": info["id"], "lecture": info["title"],
                 "unit": info.get("unit", "")} for t, s in items]

    important, highlights, topics = [], [], []
    for info in lectures:
        important += with_lecture(info.get("flagged", []), info)
        highlights += with_lecture(info.get("starred", []), info)
        for sec in info.get("sections", []):
            topics.append({"name": sec["name"], "start": sec["start"], "unit": info.get("unit", ""),
                           "lecture_id": info["id"], "lecture": info["title"]})

    return jsonify({
        "name": name,
        "lectures": [{"id": i["id"], "title": i["title"], "created": i["created"],
                      "duration": (i.get("duration") or 0), "unit": i.get("unit", ""),
                      "units": i.get("units", 0), "file_type": i.get("file_type", ""),
                      "kind": media_kind(i), "status": i["status"],
                      "suggested": len(i.get("suggested_cards", [])),
                      "flashcards": len(i.get("flashcards", []))}
                     for i in sorted([i for i in all_lectures() if subject_matches(i, name)],
                                     key=lambda i: i["created"])],
        "total_minutes": round(sum((i.get("duration") or 0) for i in lectures) / 60),
        "keywords": keywords,
        "important": important,
        "highlights": highlights,
        "topics": topics,
        "quiz": quiz_counts(all_cards(name)),
    })


# =============================================================================
#  LIVE TRANSCRIPT  (while recording on the laptop)
# =============================================================================

@app.route("/api/live", methods=["POST"])
def live_transcript():
    """Receives ~15 seconds of audio and sends back the words in it."""
    audio = request.files.get("audio")
    if audio is None:
        return jsonify({"text": ""})
    language = LANGUAGES.get(request.form.get("language", "auto"))
    extension = Path(audio.filename or "live.webm").suffix or ".webm"
    handle, path = tempfile.mkstemp(suffix=extension)
    os.close(handle)                         # Windows: close it so Whisper can open it
    try:
        audio.save(path)
        text = summarizer.transcribe_snippet(path, language)
    except Exception as error:
        print("Live transcript problem:", error)
        text = ""
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return jsonify({"text": text})


# =============================================================================
#  START THE SERVER
# =============================================================================

def answer_phone_search():
    """
    The phone app doesn't know the laptop's address (it changes on every WiFi).
    So the phone SHOUTS a message to every device on the WiFi: "LECTURE_APP_FIND".
    This function listens for that shout and answers "LECTURE_APP_HERE 5000".
    The phone then knows the laptop's address from where the answer came from.
    """
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("0.0.0.0", FIND_PORT))
    while True:
        message, phone_address = listener.recvfrom(1024)
        if message.strip() == b"LECTURE_APP_FIND":
            listener.sendto(f"LECTURE_APP_HERE {PORT}".encode(), phone_address)


def laptop_ip_address():
    """Finds the laptop's address on the WiFi (e.g. 192.168.1.23)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # doesn't really send anything
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    print("Starting... (one moment)")

    # Summaries made with an older version get remade (takes a second each –
    # no need to listen to the recording again). Your highlights and cards are kept.
    # This runs in the background so the app opens straight away, and one
    # broken lecture can never stop the app from starting.
    def improve_old_summaries():
        trained = ranker.model_id(ranker.load_model())     # new model from train.py -> remake with it
        for listed in all_lectures():
            if listed["status"] == "done" and listed.get("transcript") \
                    and (listed.get("summary_version", 1) < SUMMARY_VERSION or listed.get("ranker") != trained):
                info = load_info(listed["id"])          # a private copy we may change
                if info is None:
                    continue
                try:
                    make_summary(info, [(t, text) for t, text in info["transcript"]])
                    save_info(info)
                    print("Improved the summary of:", info["title"])
                except Exception as error:
                    print(f"Couldn't improve the summary of {info['title']}: {error}")
    threading.Thread(target=improve_old_summaries, daemon=True).start()

    # A finished summary that couldn't be saved last time (Windows locked the
    # file) is still in info.json.tmp – use it instead of transcribing again
    for folder in LECTURE_FOLDER.iterdir():
        temp = folder / "info.json.tmp"
        if temp.exists():
            try:
                saved = json.loads(temp.read_text(encoding="utf-8"))
                current = load_info(folder.name) or {}
                if saved.get("status") == "done" and current.get("status") != "done":
                    os.replace(temp, folder / "info.json")
                    print("Recovered the finished summary of:", saved.get("title"))
                else:
                    temp.unlink()
            except Exception as error:
                print("Couldn't recover", folder.name, ":", error)

    # Any lecture that was half-done or failed last time gets processed again
    for listed in all_lectures():
        if listed["status"] in ("waiting", "transcribing", "summarizing", "error") and has_audio(listed):
            info = load_info(listed["id"])
            info["status"] = "waiting"
            info.pop("error", None)
            if not info.get("duration"):
                info["duration"] = summarizer.audio_length_seconds(info["audio_path"])
            save_info(info)
            work_queue.put(info["id"])

    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=answer_phone_search, daemon=True).start()

    ip = laptop_ip_address()
    print("=" * 60)
    print(" Lecture app is running!  (keep this window open)")
    print(f"   Laptop: open http://localhost:{PORT} in your browser")
    print("   Phone:  open the Lecture Notes app – it finds the laptop by itself")
    print(f"           (if it doesn't, type this address in the app: {ip})")
    print("=" * 60)

    app.run(host="0.0.0.0", port=PORT, threaded=True)

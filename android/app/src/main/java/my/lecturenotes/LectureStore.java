package my.lecturenotes;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * LECTURE STORE – everything the app saves on the phone.
 *
 * Folders inside the app's private storage:
 *   pending/   recordings NOT yet sent to the laptop
 *                rec_1733021000000.m4a        the audio
 *                rec_1733021000000.json       its name + when it was recorded
 *                rec_1733021000000.recording  (audio still being recorded)
 *   notes/     finished notes copied from the laptop, one file per lecture,
 *              so you can read them even when the laptop is off
 *   lectures.json   the last list of lectures the laptop gave us
 *   deleted.json    lectures you deleted that the laptop still needs to delete
 */
public class LectureStore {

    /** One recording waiting to be sent. */
    public static class Pending {
        public File audio;      // the .m4a file
        public File info;       // the .json file next to it
        public String title;
        public String subject = "";
        public String language = "auto";   // auto / en / ms
        public long recorded;   // seconds since 1970 (how computers store dates)
    }

    /** One search result: a sentence in a lecture. */
    public static class Found {
        public String lectureId, title, subject, text, unit;
        public double time;
    }

    // ---------------------------------------------------------------- folders

    public static File pendingFolder(Context context) {
        File folder = new File(context.getFilesDir(), "pending");
        folder.mkdirs();
        return folder;
    }

    private static File notesFolder(Context context) {
        File folder = new File(context.getFilesDir(), "notes");
        folder.mkdirs();
        return folder;
    }

    // ------------------------------------------------- recordings not yet sent

    /** Saves the name, subject, language + date for a new recording (called when recording starts). */
    public static void saveRecordingInfo(File infoFile, String title, String subject,
                                         String language, long recordedSeconds) {
        try {
            JSONObject json = new JSONObject();
            json.put("title", title);
            json.put("subject", subject);
            json.put("language", language);
            json.put("recorded", recordedSeconds);
            writeText(infoFile, json.toString());
        } catch (JSONException | IOException ignored) {
        }
    }

    /** Changes the name/subject of a recording (used when you press stop). */
    public static void updateRecordingInfo(File infoFile, String title, String subject) {
        try {
            JSONObject json = new JSONObject(readText(infoFile));
            json.put("title", title);
            json.put("subject", subject);
            writeText(infoFile, json.toString());
        } catch (JSONException | IOException ignored) {
        }
    }

    /** A recording without a name: "Database – 3 Dec, 16:00" (or "Lecture – ...") */
    public static String defaultName(String subject, long recordedSeconds) {
        String when = new java.text.SimpleDateFormat("d MMM, HH:mm", java.util.Locale.getDefault())
                .format(new java.util.Date(recordedSeconds * 1000));
        return (subject == null || subject.isEmpty() ? "Lecture" : subject) + " – " + when;
    }

    /** All finished recordings that still need to go to the laptop (oldest first). */
    public static List<Pending> listPending(Context context) {
        List<Pending> result = new ArrayList<>();
        File[] files = pendingFolder(context).listFiles();
        if (files == null) return result;
        Arrays.sort(files);   // names start with the time, so this sorts oldest first

        for (File file : files) {
            if (!file.getName().endsWith(".m4a")) continue;   // only finished recordings

            Pending p = new Pending();
            p.audio = file;
            p.info = new File(file.getPath().replace(".m4a", ".json"));
            p.title = "";
            p.recorded = file.lastModified() / 1000;
            try {
                JSONObject json = new JSONObject(readText(p.info));
                p.title = json.optString("title", "");
                p.subject = json.optString("subject", "");
                p.language = json.optString("language", "auto");
                p.recorded = json.optLong("recorded", p.recorded);
            } catch (Exception ignored) {
                // no info file – use the defaults above
            }
            result.add(p);
        }
        return result;
    }

    public static void deletePending(Pending p) {
        p.audio.delete();
        p.info.delete();
    }

    /**
     * If the app was force-closed in the middle of a recording, a half-finished
     * ".recording" file is left behind. It can't be played, so we remove it.
     */
    public static void cleanUpBrokenRecordings(Context context) {
        File[] files = pendingFolder(context).listFiles();
        if (files == null) return;
        for (File file : files) {
            if (file.getName().endsWith(".recording")) {
                file.delete();
                new File(file.getPath().replace(".recording", ".json")).delete();
            }
        }
    }

    // ------------------------------------------------ lectures from the laptop

    public static void saveLectureList(Context context, JSONArray lectures) {
        try {
            writeText(new File(context.getFilesDir(), "lectures.json"), lectures.toString());
        } catch (IOException ignored) {
        }
    }

    /** The saved list of lectures, without the ones you deleted. */
    public static JSONArray loadLectureList(Context context) {
        JSONArray all;
        try {
            all = new JSONArray(readText(new File(context.getFilesDir(), "lectures.json")));
        } catch (Exception e) {
            return new JSONArray();   // nothing saved yet
        }
        Set<String> deleted = listDeleted(context);
        JSONArray result = new JSONArray();
        for (int i = 0; i < all.length(); i++) {
            JSONObject lecture = all.optJSONObject(i);
            if (lecture != null && !deleted.contains(lecture.optString("id"))) result.put(lecture);
        }
        return result;
    }

    // ------------------------------------------------------- deleting lectures
    //  When you delete a lecture on the phone, we remove it here straight away
    //  and write its id in "deleted.json". The next time the phone reaches the
    //  laptop, Syncer tells the laptop to delete it too, then forgets the id.
    //  (So deleting works even when the laptop is off.)

    public static void markDeleted(Context context, String lectureId) {
        notesFile(context, lectureId).delete();
        Set<String> deleted = listDeleted(context);
        deleted.add(lectureId);
        saveDeleted(context, deleted);
    }

    public static Set<String> listDeleted(Context context) {
        Set<String> ids = new HashSet<>();
        try {
            JSONArray array = new JSONArray(readText(new File(context.getFilesDir(), "deleted.json")));
            for (int i = 0; i < array.length(); i++) ids.add(array.optString(i));
        } catch (Exception ignored) {
            // no file yet – nothing deleted
        }
        return ids;
    }

    /** The laptop has deleted it too, so we don't need to remember it any more. */
    public static void forgetDeleted(Context context, String lectureId) {
        Set<String> deleted = listDeleted(context);
        deleted.remove(lectureId);
        saveDeleted(context, deleted);
    }

    private static void saveDeleted(Context context, Set<String> ids) {
        JSONArray array = new JSONArray();
        for (String id : ids) array.put(id);
        try {
            writeText(new File(context.getFilesDir(), "deleted.json"), array.toString());
        } catch (IOException ignored) {
        }
    }

    public static boolean hasNotes(Context context, String lectureId) {
        return notesFile(context, lectureId).exists();
    }

    /**
     * True if our saved notes are the latest version. When you edit, rename or
     * star something (on the laptop or phone), the laptop changes "updated",
     * so we know to download the notes again.
     */
    public static boolean notesUpToDate(Context context, String lectureId, double laptopUpdated) {
        JSONObject saved = loadNotes(context, lectureId);
        return saved != null && saved.optDouble("updated", 0) >= laptopUpdated;
    }

    /** Every subject used so far (for suggestions and the filter). */
    public static List<String> allSubjects(Context context) {
        Set<String> subjects = new java.util.TreeSet<>(String.CASE_INSENSITIVE_ORDER);
        JSONArray lectures = loadLectureList(context);
        for (int i = 0; i < lectures.length(); i++) {
            JSONObject lecture = lectures.optJSONObject(i);
            if (lecture != null && !lecture.optString("subject").isEmpty()) subjects.add(lecture.optString("subject"));
        }
        for (Pending p : listPending(context)) {
            if (!p.subject.isEmpty()) subjects.add(p.subject);
        }
        return new ArrayList<>(subjects);
    }

    /**
     * SEARCH (works offline): looks through the saved notes of every lecture
     * for sentences containing ALL the words you typed.
     */
    public static List<Found> search(Context context, String query) {
        List<Found> results = new ArrayList<>();
        String[] words = query.toLowerCase().trim().split("\\s+");
        if (query.trim().isEmpty()) return results;
        Set<String> deleted = listDeleted(context);

        File[] files = notesFolder(context).listFiles();
        if (files == null) return results;
        for (File file : files) {
            JSONObject lecture;
            try {
                lecture = new JSONObject(readText(file));
            } catch (Exception e) {
                continue;
            }
            if (deleted.contains(lecture.optString("id"))) continue;
            JSONArray transcript = lecture.optJSONArray("transcript");
            if (transcript == null) continue;
            for (int i = 0; i < transcript.length(); i++) {
                JSONArray line = transcript.optJSONArray(i);
                if (line == null) continue;
                String text = line.optString(1, "");
                if (containsAll(text.toLowerCase(), words)) {
                    Found f = new Found();
                    f.lectureId = lecture.optString("id");
                    f.title = lecture.optString("title");
                    f.subject = lecture.optString("subject", "");
                    f.time = line.optDouble(0, 0);
                    f.unit = lecture.optString("unit", "");
                    f.text = text;
                    results.add(f);
                    if (results.size() >= 200) return results;
                }
            }
        }
        return results;
    }

    /**
     * The saved notes of every finished lecture (optionally only one subject),
     * oldest first. subject: "" = all, "__none__" = lectures without a subject.
     */
    public static List<JSONObject> allNotes(Context context, String subject) {
        List<JSONObject> result = new ArrayList<>();
        Set<String> deleted = listDeleted(context);
        File[] files = notesFolder(context).listFiles();
        if (files == null) return result;
        for (File file : files) {
            if (!file.getName().endsWith(".json")) continue;
            try {
                JSONObject lecture = new JSONObject(readText(file));
                if (deleted.contains(lecture.optString("id"))) continue;
                String s = lecture.optString("subject", "");
                boolean matches = subject.isEmpty()
                        || (subject.equals("__none__") ? s.isEmpty() : s.equalsIgnoreCase(subject));
                if (matches) result.add(lecture);
            } catch (Exception ignored) {
            }
        }
        result.sort((a, b) -> Double.compare(a.optDouble("created", 0), b.optDouble("created", 0)));
        return result;
    }

    private static boolean containsAll(String text, String[] words) {
        for (String word : words) {
            if (!text.contains(word)) return false;
        }
        return true;
    }

    public static void saveNotes(Context context, String lectureId, String json) {
        try {
            writeText(notesFile(context, lectureId), json);
        } catch (IOException ignored) {
        }
    }

    public static JSONObject loadNotes(Context context, String lectureId) {
        try {
            return new JSONObject(readText(notesFile(context, lectureId)));
        } catch (Exception e) {
            return null;
        }
    }

    private static File notesFile(Context context, String lectureId) {
        // keep only safe characters in the file name
        String safeName = lectureId.replaceAll("[^A-Za-z0-9-]", "");
        return new File(notesFolder(context), safeName + ".json");
    }

    // ------------------------------------------------------- small helpers

    static String readText(File file) throws IOException {
        try (FileInputStream in = new FileInputStream(file)) {
            byte[] bytes = new byte[(int) file.length()];
            int read = 0;
            while (read < bytes.length) {
                int n = in.read(bytes, read, bytes.length - read);
                if (n < 0) break;
                read += n;
            }
            return new String(bytes, 0, read, StandardCharsets.UTF_8);
        }
    }

    static void writeText(File file, String text) throws IOException {
        // write to a temporary file first, then rename – so a crash never leaves half a file
        File temp = new File(file.getPath() + ".tmp");
        try (FileOutputStream out = new FileOutputStream(temp)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
        if (!temp.renameTo(file)) {
            file.delete();
            temp.renameTo(file);
        }
    }
}

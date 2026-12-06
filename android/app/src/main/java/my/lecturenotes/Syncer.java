package my.lecturenotes;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * SYNCER – keeps the phone and laptop up to date. Each time it runs:
 *   1. Find the laptop (if it's off, stop here – try again later)
 *   2. Tell it about lectures you deleted, then send every recording waiting on the phone
 *   3. Download the list of lectures
 *   4. Download the notes of any finished lecture we don't have yet
 *
 * MainActivity runs this every few seconds while the app is open,
 * and RecordingService runs it right after a recording ends.
 */
public class Syncer {

    // Shared info the screen can show
    public static volatile boolean laptopFound = false;
    public static volatile String laptopRecording = null;  // e.g. "Laptop" if the laptop is recording
    public static volatile String sendingTitle = null;     // name of the recording being sent right now
    public static volatile boolean laptopStillWorking = false;  // some lectures not summarized yet

    /** Titles of lectures whose summary arrived for the FIRST time in the last sync (for notifications). */
    public static volatile java.util.List<String> newlyReady = new java.util.ArrayList<>();

    /** "synchronized" = only one sync at a time, even if called from two places at once. */
    public static synchronized boolean syncNow(Context context) {
        // 1. Find the laptop
        String laptop = LaptopConnection.find(context);
        laptopFound = (laptop != null);
        if (laptop == null) {
            laptopRecording = null;
            return false;
        }

        try {
            // 2a. Tell the laptop about lectures you deleted on the phone
            for (String id : LectureStore.listDeleted(context)) {
                int code = LaptopConnection.deleteLecture(laptop, id);
                if (code == 200 || code == 404) LectureStore.forgetDeleted(context, id);
            }

            // 2b. Send waiting recordings, oldest first
            for (LectureStore.Pending recording : LectureStore.listPending(context)) {
                sendingTitle = recording.title.isEmpty() ? "recording" : recording.title;
                String newId = LaptopConnection.upload(laptop, recording);
                if (newId != null) {
                    if (!recording.audio.exists() && !newId.isEmpty()) {
                        // You deleted it while it was being sent – delete it on the laptop too
                        LectureStore.markDeleted(context, newId);
                        LaptopConnection.deleteLecture(laptop, newId);
                        LectureStore.forgetDeleted(context, newId);
                    }
                    LectureStore.deletePending(recording);   // laptop has it now
                }
            }
            sendingTitle = null;

            // 3. Get the list of lectures + who is recording
            JSONObject status = new JSONObject(LaptopConnection.get(laptop + "/api/status"));
            laptopRecording = status.isNull("recording_device") ? null : status.optString("recording_device");
            JSONArray lectures = status.getJSONArray("lectures");
            LectureStore.saveLectureList(context, lectures);

            // 4. Download notes for finished lectures we don't have yet,
            //    or that changed (edited, renamed, starred...) since we saved them
            java.util.List<String> ready = new java.util.ArrayList<>();
            boolean stillWorking = false;
            for (int i = 0; i < lectures.length(); i++) {
                JSONObject lecture = lectures.getJSONObject(i);
                String id = lecture.getString("id");
                String lectureStatus = lecture.optString("status");
                if (!"done".equals(lectureStatus) && !"error".equals(lectureStatus)) stillWorking = true;
                if (!"done".equals(lectureStatus)) continue;

                boolean firstTime = !LectureStore.hasNotes(context, id);
                if (firstTime || !LectureStore.notesUpToDate(context, id, lecture.optDouble("updated", 0))) {
                    String notes = LaptopConnection.get(laptop + "/api/lecture/" + id);
                    LectureStore.saveNotes(context, id, notes);
                    if (firstTime) ready.add(lecture.optString("title"));
                }
            }
            newlyReady = ready;
            laptopStillWorking = stillWorking;
            return true;

        } catch (Exception e) {
            laptopFound = false;   // connection dropped half-way – we'll try again next time
            return false;
        } finally {
            sendingTitle = null;
        }
    }
}

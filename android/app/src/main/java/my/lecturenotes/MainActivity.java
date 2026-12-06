package my.lecturenotes;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.AutoCompleteTextView;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * MAIN SCREEN – three tabs at the bottom:
 *
 *   RECORD     connection status · lecture name, subject, language · big record button
 *   LECTURES   search · subject filter · list (waiting recordings + lectures from the laptop)
 *   STUDY      quiz all subjects · each subject with its overview and quiz
 *
 * While this screen is open it syncs with the laptop every 5 seconds.
 * (When it's closed, SyncJobService keeps syncing in the background.)
 */
public class MainActivity extends Activity {

    // ---- Things on the screen ----
    private View pageRecord, pageLectures, pageStudy;
    private TextView tabRecord, tabLectures, tabStudy;
    private EditText titleInput, searchInput;
    private boolean filledFromRecording = false;   // name/subject put back after reopening
    private AutoCompleteTextView subjectInput;
    private Spinner languageInput;
    private ImageButton recordButton;
    private Button cancelButton;
    private TextView timerText, messageText, laptopStatus, laptopProblem, listHeading;
    private LinearLayout lectureList, subjectFilter, studyList;

    // ---- Settings / state ----
    private static final String[] LANGUAGE_LABELS = {"Detect automatically", "English", "Bahasa Melayu"};
    private static final String[] LANGUAGE_CODES = {"auto", "en", "ms"};
    private static final String NO_SUBJECT = "__none__";
    private static final int ACCENT = Color.parseColor("#4F46E5");
    private static final int MUTED = Color.parseColor("#6B7280");
    private static final int TEXT = Color.parseColor("#17181C");

    private int currentTab = 0;                  // 0 = Record, 1 = Lectures, 2 = Study
    private String chosenSubject = "";           // "" = all subjects
    private List<String> shownSubjects = new ArrayList<>();

    // "handler" runs code on the screen's thread; "background" runs network code
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService background = Executors.newCachedThreadPool();
    private volatile boolean syncRunning = false;
    private boolean screenVisible = false;

    // ====================================================================
    //  STARTING UP
    // ====================================================================

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        pageRecord = findViewById(R.id.pageRecord);
        pageLectures = findViewById(R.id.pageLectures);
        pageStudy = findViewById(R.id.pageStudy);
        tabRecord = findViewById(R.id.tabRecord);
        tabLectures = findViewById(R.id.tabLectures);
        tabStudy = findViewById(R.id.tabStudy);
        titleInput = findViewById(R.id.titleInput);
        subjectInput = findViewById(R.id.subjectInput);
        languageInput = findViewById(R.id.languageInput);
        recordButton = findViewById(R.id.recordButton);
        cancelButton = findViewById(R.id.cancelButton);
        timerText = findViewById(R.id.timerText);
        messageText = findViewById(R.id.messageText);
        laptopStatus = findViewById(R.id.laptopStatus);
        laptopProblem = findViewById(R.id.laptopProblem);
        listHeading = findViewById(R.id.listHeading);
        searchInput = findViewById(R.id.searchInput);
        lectureList = findViewById(R.id.lectureList);
        subjectFilter = findViewById(R.id.subjectFilter);
        studyList = findViewById(R.id.studyList);

        languageInput.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, LANGUAGE_LABELS));

        tabRecord.setOnClickListener(v -> showTab(0));
        tabLectures.setOnClickListener(v -> showTab(1));
        tabStudy.setOnClickListener(v -> showTab(2));
        recordButton.setOnClickListener(v -> onRecordPressed());
        laptopStatus.setOnClickListener(v -> {
            if (LaptopConnection.notPaired || !LaptopConnection.isPaired(this)) showPairDialog();
        });
        cancelButton.setOnClickListener(v -> onCancelPressed());
        searchInput.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) { }
            @Override public void afterTextChanged(Editable s) { updateLectures(); }
        });

        if (savedInstanceState != null) currentTab = savedInstanceState.getInt("tab", 0);
        showTab(currentTab);

        if (!RecordingService.isRecording) LectureStore.cleanUpBrokenRecordings(this);
        askForPermissions();
        SyncJobService.schedule(this);   // keep syncing in the background, even when the app is closed
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putInt("tab", currentTab);
    }

    @Override
    protected void onResume() {
        super.onResume();
        screenVisible = true;
        updateScreen();
        handler.post(timerTick);
        handler.post(syncTick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        screenVisible = false;
        handler.removeCallbacks(timerTick);
        handler.removeCallbacks(syncTick);
    }

    // ====================================================================
    //  TABS
    // ====================================================================

    private void showTab(int tab) {
        currentTab = tab;
        pageRecord.setVisibility(tab == 0 ? View.VISIBLE : View.GONE);
        pageLectures.setVisibility(tab == 1 ? View.VISIBLE : View.GONE);
        pageStudy.setVisibility(tab == 2 ? View.VISIBLE : View.GONE);
        styleTab(tabRecord, tab == 0);
        styleTab(tabLectures, tab == 1);
        styleTab(tabStudy, tab == 2);
        setTitle(tab == 0 ? "Lecture Notes" : tab == 1 ? "Lectures" : "Study");
        updateScreen();
    }

    private void styleTab(TextView tab, boolean on) {
        int color = on ? ACCENT : Color.parseColor("#8A8F98");
        tab.setTextColor(color);
        tab.setTypeface(null, on ? Typeface.BOLD : Typeface.NORMAL);
        tab.setCompoundDrawableTintList(ColorStateList.valueOf(color));
    }

    // ====================================================================
    //  PERMISSIONS (microphone + notifications)
    // ====================================================================

    private void askForPermissions() {
        List<String> needed = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.RECORD_AUDIO);
        }
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS);
        }
        if (!needed.isEmpty()) requestPermissions(needed.toArray(new String[0]), 1);
    }

    private boolean hasMicrophonePermission() {
        return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    // ====================================================================
    //  RECORD / STOP / DISCARD
    // ====================================================================

    private void onRecordPressed() {
        if (RecordingService.isRecording) {
            // send the name/subject as they are NOW – you may have typed them during the lecture
            Intent stop = new Intent(this, RecordingService.class);
            stop.setAction(RecordingService.ACTION_STOP);
            stop.putExtra(RecordingService.EXTRA_TITLE, titleInput.getText().toString().trim());
            stop.putExtra(RecordingService.EXTRA_SUBJECT, subjectInput.getText().toString().trim());
            startService(stop);
            titleInput.setText("");                 // ready for the next lecture
            filledFromRecording = false;
            showMessage("Saved. It's sent to your laptop and summarized – see the Lectures tab.");
            handler.postDelayed(this::updateScreen, 300);
            return;
        }
        if (!hasMicrophonePermission()) {
            showMessage("Please allow the microphone first.");
            askForPermissions();
            return;
        }

        recordButton.setEnabled(false);
        showMessage("Getting ready…");

        // Ask the laptop "can I record?" (only one device at a time)
        background.execute(() -> {
            String laptop = LaptopConnection.find(this);
            boolean laptopBusy = false;
            if (laptop != null) {
                try {
                    laptopBusy = LaptopConnection.sendDevice(laptop + "/api/start") == 409;
                } catch (Exception ignored) {
                    laptop = null;   // lost connection – record offline
                }
            }
            final boolean busy = laptopBusy;
            final boolean online = laptop != null;

            handler.post(() -> {
                recordButton.setEnabled(true);
                if (busy) {
                    showMessage("Your laptop is recording right now. Only one device can record at a time.");
                    return;
                }
                startRecorder();
                showMessage(online ? "Recording… you can lock the screen."
                                   : "Recording… The laptop isn't connected – the audio is kept on the phone and sent later.");
                handler.postDelayed(() -> {      // check the microphone really started
                    if (!RecordingService.isRecording) {
                        showMessage("Couldn't start the microphone. Is another app using it?");
                        updateScreen();
                    }
                }, 1500);
            });
        });
    }

    private void startRecorder() {
        Intent intent = new Intent(this, RecordingService.class);
        intent.setAction(RecordingService.ACTION_START);
        intent.putExtra(RecordingService.EXTRA_TITLE, titleInput.getText().toString().trim());
        intent.putExtra(RecordingService.EXTRA_SUBJECT, subjectInput.getText().toString().trim());
        intent.putExtra(RecordingService.EXTRA_LANGUAGE,
                LANGUAGE_CODES[Math.max(0, languageInput.getSelectedItemPosition())]);
        startForegroundService(intent);
        // the name stays in the box during the lecture (you can still change it)
        handler.postDelayed(this::updateScreen, 300);
    }

    private void onCancelPressed() {
        new AlertDialog.Builder(this)
                .setTitle("Discard this recording?")
                .setMessage("The audio recorded so far will be thrown away.")
                .setPositiveButton("Discard", (dialog, which) -> {
                    sendToRecorder(RecordingService.ACTION_CANCEL);
                    showMessage("Recording discarded.");
                    background.execute(() -> {           // tell the laptop we stopped
                        String laptop = LaptopConnection.find(this);
                        if (laptop != null) {
                            try {
                                LaptopConnection.sendDevice(laptop + "/api/cancel");
                            } catch (Exception ignored) {
                            }
                        }
                    });
                    handler.postDelayed(this::updateScreen, 300);
                })
                .setNegativeButton("Keep recording", null)
                .show();
    }

    private void sendToRecorder(String action) {
        Intent intent = new Intent(this, RecordingService.class);
        intent.setAction(action);
        startService(intent);
    }

    // ====================================================================
    //  REPEATING JOBS: timer (every 0.5 s) and syncing (every 5 s)
    // ====================================================================

    private final Runnable timerTick = new Runnable() {
        @Override
        public void run() {
            if (RecordingService.isRecording) {
                long seconds = (System.currentTimeMillis() - RecordingService.startedAtMillis) / 1000;
                timerText.setText(NotesActivity.timeLabel(seconds));
            }
            handler.postDelayed(this, 500);
        }
    };

    private final Runnable syncTick = new Runnable() {
        @Override
        public void run() {
            if (!syncRunning) {
                syncRunning = true;
                background.execute(() -> {
                    Syncer.syncNow(getApplicationContext());
                    syncRunning = false;
                    handler.post(() -> {
                        if (screenVisible) updateScreen();
                    });
                });
            }
            handler.postDelayed(this, 5000);
        }
    };

    // ====================================================================
    //  UPDATING THE SCREEN
    // ====================================================================

    private void updateScreen() {
        updateRecordPage();
        if (currentTab == 1) updateLectures();
        if (currentTab == 2) updateStudy();
    }

    // ---------------------------------------------------------- RECORD tab
    private void updateRecordPage() {
        // Connection pill
        if (Syncer.sendingTitle != null) {
            setPill(true, "⬆  Sending \"" + Syncer.sendingTitle + "\"…");
        } else if (Syncer.laptopFound) {
            setPill(true, "●  Connected to laptop");
        } else if (LaptopConnection.notPaired || !LaptopConnection.isPaired(this)) {
            setPill(false, "●  Not paired with your laptop – tap here to pair");
        } else {
            setPill(false, "●  Laptop not connected – recordings are kept on the phone");
        }
        String why = LaptopConnection.lastProblem;
        laptopProblem.setVisibility(!Syncer.laptopFound && !why.isEmpty() && !LaptopConnection.notPaired
                ? View.VISIBLE : View.GONE);
        laptopProblem.setText(why);

        // Record button
        boolean recording = RecordingService.isRecording;
        String other = Syncer.laptopRecording;
        boolean otherIsRecording = other != null && !other.equals(LaptopConnection.DEVICE_NAME);

        if (recording) {
            recordButton.setBackgroundResource(R.drawable.record_round_stop);
            recordButton.setImageResource(R.drawable.ic_stop);
            recordButton.setContentDescription("Stop recording");
            recordButton.setEnabled(true);
            cancelButton.setVisibility(View.VISIBLE);
            languageInput.setEnabled(false);      // name + subject stay editable while recording
            // App reopened during a recording: show its name and subject again
            if (!filledFromRecording) {
                filledFromRecording = true;
                if (titleInput.getText().length() == 0) titleInput.setText(RecordingService.currentTitle);
                if (subjectInput.getText().length() == 0) subjectInput.setText(RecordingService.currentSubject);
            }
        } else {
            recordButton.setImageResource(R.drawable.ic_mic);
            recordButton.setContentDescription("Start recording");
            cancelButton.setVisibility(View.GONE);
            timerText.setText("00:00");
            setInputsEnabled(true);
            if (otherIsRecording) {
                recordButton.setBackgroundResource(R.drawable.record_round_off);
                recordButton.setEnabled(false);
                showMessage("Your " + other.toLowerCase() + " is recording right now.");
            } else {
                recordButton.setBackgroundResource(R.drawable.record_round);
                recordButton.setEnabled(true);
            }
        }

        // Subject suggestions
        List<String> subjects = LectureStore.allSubjects(this);
        if (!subjects.equals(shownSubjects)) {
            shownSubjects = subjects;
            subjectInput.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_dropdown_item_1line, subjects));
        }
    }

    private void setPill(boolean ok, String text) {
        laptopStatus.setText(text);
        laptopStatus.setBackgroundResource(ok ? R.drawable.pill_ok : R.drawable.pill_off);
        laptopStatus.setTextColor(Color.parseColor(ok ? "#15803D" : "#A16207"));
    }

    private void setInputsEnabled(boolean enabled) {
        titleInput.setEnabled(enabled);
        subjectInput.setEnabled(enabled);
        languageInput.setEnabled(enabled);
    }

    // -------------------------------------------------------- LECTURES tab
    private void updateLectures() {
        lectureList.removeAllViews();
        String query = searchInput.getText().toString().trim();
        if (!query.isEmpty()) {
            subjectFilter.removeAllViews();
            showSearchResults(query);
            return;
        }

        // Subject chips
        List<String> subjects = LectureStore.allSubjects(this);
        if (!chosenSubject.isEmpty() && !chosenSubject.equals(NO_SUBJECT) && !subjects.contains(chosenSubject)) {
            chosenSubject = "";
        }
        subjectFilter.removeAllViews();
        if (!subjects.isEmpty()) {
            addChip("All", "");
            for (String subject : subjects) addChip(subject, subject);
            addChip("No subject", NO_SUBJECT);
        }

        int rows = 0;

        // 1. Recordings still on the phone
        for (LectureStore.Pending p : LectureStore.listPending(this)) {
            if (!matchesFilter(p.subject)) continue;
            String title = p.title.isEmpty() ? LectureStore.defaultName(p.subject, p.recorded) : p.title;
            Runnable delete = () -> confirmDelete(title, "It hasn't been sent to the laptop yet.",
                    () -> LectureStore.deletePending(p));
            addRow(lectureList, title, join(p.subject, formatDate(p.recorded), "on this phone"),
                    "Waiting to send", "#A16207", delete, delete);
            rows++;
        }

        // 2. Lectures from the laptop (saved copy, so it works offline too)
        JSONArray lectures = LectureStore.loadLectureList(this);
        for (int i = 0; i < lectures.length(); i++) {
            JSONObject lecture = lectures.optJSONObject(i);
            if (lecture == null || !matchesFilter(lecture.optString("subject"))) continue;
            String id = lecture.optString("id");
            String status = lecture.optString("status");
            String badge, color;
            switch (status) {
                case "done":         badge = "Ready";         color = "#15803D"; break;
                case "error":        badge = "Failed";        color = "#DC2626"; break;
                case "transcribing": badge = "Transcribing";  color = "#A16207"; break;
                case "summarizing":  badge = "Summarizing";   color = "#A16207"; break;
                default:             badge = "In queue";      color = "#A16207"; break;
            }
            String progressInfo = "";
            boolean working = !status.equals("done") && !status.equals("error");
            if (working && Syncer.laptopFound) {
                int percent = lecture.isNull("progress") ? 0 : lecture.optInt("progress", 0);
                if (status.equals("transcribing")) badge += " " + percent + "%";
                long eta = lecture.isNull("eta") ? -1 : lecture.optLong("eta", -1);
                badge += "\n" + etaLabel(eta);
                progressInfo = badge.replace("\n", " · ") + (eta >= 0 ? " (around " + readyAt(eta) + ")" : "");
            }
            long minutes = Math.round(lecture.optDouble("duration", 0) / 60);
            boolean document = !lecture.optString("unit", "").isEmpty();
            String subtitle = join(lecture.optString("subject"), formatDate((long) lecture.optDouble("created", 0)),
                    document || minutes > 0 ? NotesActivity.lengthLabel(lecture) : "");
            String title = lecture.optString("title");
            String waitText = progressInfo.isEmpty() ? "your laptop is still working on it" : progressInfo;
            Runnable delete = () -> confirmDelete(title, "", () -> LectureStore.markDeleted(this, id));
            Runnable open = () -> {
                if (LectureStore.hasNotes(this, id)) openLecture(id);
                else confirmDelete(title, "Not ready yet: " + waitText + ".\n\nTap Cancel to wait, or delete it.",
                        () -> LectureStore.markDeleted(this, id));
            };
            addRow(lectureList, title, subtitle, badge, color, open, delete);
            rows++;
        }

        listHeading.setText("Lectures");
        if (rows == 0) {
            addEmpty(lectureList, chosenSubject.isEmpty() ? "No lectures yet.\nGo to Record to make your first one."
                                                          : "No lectures for this subject yet.");
        }
    }

    private void showSearchResults(String query) {
        List<LectureStore.Found> results = LectureStore.search(this, query);
        listHeading.setText(results.size() + (results.size() == 1 ? " result" : " results"));
        for (LectureStore.Found f : results) {
            Runnable open = () -> {
                Intent intent = new Intent(this, NotesActivity.class);
                intent.putExtra(NotesActivity.EXTRA_ID, f.lectureId);
                intent.putExtra(NotesActivity.EXTRA_JUMP_TO, f.time);
                startActivity(intent);
            };
            addRow(lectureList, f.text, join(f.subject, f.title, NotesActivity.posLabel(f.time, f.unit)),
                    "", "#6B7280", open, open);
        }
        if (results.isEmpty()) addEmpty(lectureList, "Nothing found for \"" + query + "\".");
    }

    // ----------------------------------------------------------- STUDY tab
    private void updateStudy() {
        studyList.removeAllViews();
        addTitle(studyList, "Study");
        addHint(studyList, "Quiz yourself with flashcards. Cards you know come back in a few days; "
                + "cards you don't know come back soon.");

        List<QuizActivity.Card> all = QuizActivity.loadCards(this, "");
        int[] counts = QuizActivity.counts(all);
        if (LectureStore.allNotes(this, "").isEmpty()) {
            LinearLayout box = card(studyList);
            addEmpty(box, "Nothing to study yet.\nFinished lectures and their flashcards appear here.");
            return;
        }

        // Quiz everything
        LinearLayout allBox = card(studyList);
        addRow(allBox, "All subjects", counts[0] + " flashcards · " + counts[2] + " learned",
                counts[1] > 0 ? counts[1] + " to review" : "Up to date", counts[1] > 0 ? "#4F46E5" : "#15803D",
                () -> openQuiz(""), () -> openQuiz(""));

        // Each subject
        TextView heading = addHint(studyList, "SUBJECTS");
        heading.setTypeface(null, Typeface.BOLD);
        heading.setPadding(0, dp(18), 0, dp(6));
        LinearLayout box = card(studyList);
        List<String> subjects = new ArrayList<>(LectureStore.allSubjects(this));
        boolean anyWithout = !LectureStore.allNotes(this, NO_SUBJECT).isEmpty();
        if (anyWithout) subjects.add(NO_SUBJECT);
        for (String subject : subjects) {
            List<JSONObject> lectures = LectureStore.allNotes(this, subject);
            if (lectures.isEmpty()) continue;
            int[] c = QuizActivity.counts(QuizActivity.loadCards(this, subject));
            String name = subject.equals(NO_SUBJECT) ? "No subject" : subject;
            addRow(box, name, lectures.size() + " lectures · " + c[0] + " flashcards",
                    c[1] > 0 ? c[1] + " to review" : "", "#4F46E5",
                    () -> openSubject(subject), () -> openQuiz(subject));
        }
        addHint(studyList, "Tap a subject for its overview. Press and hold to start its quiz.")
                .setPadding(0, dp(10), 0, 0);
    }

    private void openQuiz(String subject) {
        Intent intent = new Intent(this, QuizActivity.class);
        intent.putExtra(QuizActivity.EXTRA_SUBJECT, subject);
        startActivity(intent);
    }

    private void openSubject(String subject) {
        Intent intent = new Intent(this, SubjectActivity.class);
        intent.putExtra(SubjectActivity.EXTRA_SUBJECT, subject);
        startActivity(intent);
    }

    private void openLecture(String lectureId) {
        Intent intent = new Intent(this, NotesActivity.class);
        intent.putExtra(NotesActivity.EXTRA_ID, lectureId);
        startActivity(intent);
    }

    // ====================================================================
    //  BUILDING BLOCKS
    // ====================================================================

    /** One row:   Title                      Badge
     *             subtitle                              */
    private void addRow(LinearLayout parent, String title, String subtitle, String badge, String badgeColor,
                        Runnable onTap, Runnable onHold) {
        if (parent.getChildCount() > 0 && parent != studyList) {
            View line = new View(this);                       // thin divider between rows
            line.setBackgroundColor(Color.parseColor("#EEF0F3"));
            parent.addView(line, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 1));
        }
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(0, dp(14), 0, dp(14));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        TextView titleView = new TextView(this);
        titleView.setText(title);
        titleView.setTextSize(15);
        titleView.setTypeface(null, Typeface.BOLD);
        titleView.setTextColor(TEXT);
        TextView subtitleView = new TextView(this);
        subtitleView.setText(subtitle);
        subtitleView.setTextSize(12.5f);
        subtitleView.setTextColor(MUTED);
        subtitleView.setPadding(0, dp(2), 0, 0);
        texts.addView(titleView);
        texts.addView(subtitleView);
        row.addView(texts);

        if (!badge.isEmpty()) {
            TextView badgeView = new TextView(this);
            badgeView.setText(badge);
            badgeView.setTextSize(12);
            badgeView.setGravity(Gravity.END);
            badgeView.setTextColor(Color.parseColor(badgeColor));
            badgeView.setPadding(dp(10), 0, 0, 0);
            row.addView(badgeView);
        }
        row.setOnClickListener(v -> onTap.run());
        row.setOnLongClickListener(v -> {
            onHold.run();
            return true;
        });
        parent.addView(row);
    }

    private LinearLayout card(LinearLayout parent) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackgroundResource(R.drawable.card);
        box.setPadding(dp(16), 0, dp(16), 0);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(10);
        parent.addView(box, params);
        return box;
    }

    private void addTitle(LinearLayout parent, String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(22);
        v.setTypeface(null, Typeface.BOLD);
        v.setTextColor(TEXT);
        parent.addView(v);
    }

    private TextView addHint(LinearLayout parent, String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(13);
        v.setTextColor(MUTED);
        v.setPadding(0, dp(4), 0, 0);
        parent.addView(v);
        return v;
    }

    private void addEmpty(LinearLayout parent, String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(14);
        v.setTextColor(MUTED);
        v.setGravity(Gravity.CENTER);
        v.setPadding(0, dp(28), 0, dp(28));
        parent.addView(v);
    }

    /** One subject filter chip. The chosen one is filled. */
    private void addChip(String label, String value) {
        TextView chip = new TextView(this);
        boolean on = chosenSubject.equals(value);
        chip.setText(label);
        chip.setTextSize(13);
        chip.setTextColor(on ? Color.WHITE : TEXT);
        chip.setBackgroundResource(on ? R.drawable.chip_on : R.drawable.chip);
        chip.setPadding(dp(14), dp(7), dp(14), dp(7));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.rightMargin = dp(6);
        chip.setLayoutParams(params);
        chip.setOnClickListener(v -> {
            chosenSubject = value;
            updateLectures();
        });
        subjectFilter.addView(chip);
    }

    private boolean matchesFilter(String subject) {
        if (chosenSubject.isEmpty()) return true;
        if (chosenSubject.equals(NO_SUBJECT)) return subject == null || subject.isEmpty();
        return chosenSubject.equalsIgnoreCase(subject);
    }

    /** "Delete …?" box. If you press Delete, runs deleteAction, then refreshes. */
    private void confirmDelete(String title, String extraInfo, Runnable deleteAction) {
        String message = "The recording, transcript and notes are deleted on this phone and your laptop. "
                + "This can't be undone.";
        if (!extraInfo.isEmpty()) message = extraInfo + "\n\n" + message;
        new AlertDialog.Builder(this)
                .setTitle("Delete \"" + title + "\"?")
                .setMessage(message)
                .setPositiveButton("Delete", (dialog, which) -> {
                    deleteAction.run();
                    Toast.makeText(this, "Deleted", Toast.LENGTH_SHORT).show();
                    updateScreen();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    // ====================================================================
    //  MENU (⋮): laptop address, free up space
    // ====================================================================

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add("Pair with laptop");
        menu.add("Laptop address");
        menu.add("Free up space on laptop");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        if ("Free up space on laptop".contentEquals(item.getTitle())) {
            freeUpSpace();
            return true;
        }
        if ("Pair with laptop".contentEquals(item.getTitle())) {
            showPairDialog();
            return true;
        }
        EditText input = new EditText(this);
        input.setHint("Leave empty to find it automatically");
        input.setText(LaptopConnection.getManualAddress(this));
        input.setSingleLine(true);
        new AlertDialog.Builder(this)
                .setTitle("Laptop address")
                .setMessage("Usually not needed. If the phone can't find the laptop, enter the address shown "
                        + "in the laptop app under Settings, e.g. 192.168.1.5")
                .setView(input)
                .setPositiveButton("Save", (dialog, which) -> {
                    LaptopConnection.setManualAddress(this, input.getText().toString());
                    Toast.makeText(this, "Saved. Connecting…", Toast.LENGTH_SHORT).show();
                })
                .setNegativeButton("Cancel", null)
                .show();
        return true;
    }

    /**
     * PAIRING: on the laptop, Settings -> "Pair a phone" shows a 6-digit code.
     * Typing it here gives this phone its own secret key. Only paired phones
     * can use the laptop app – anyone else on the WiFi is refused.
     */
    private void showPairDialog() {
        EditText input = new EditText(this);
        input.setHint("6-digit code");
        input.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
        input.setTextSize(24);
        input.setGravity(Gravity.CENTER);
        new AlertDialog.Builder(this)
                .setTitle("Pair with your laptop")
                .setMessage("On the laptop, open Lecture Notes → Settings → \"Pair a phone\". "
                        + "Type the 6-digit code it shows. Your phone and laptop must be on the same WiFi.")
                .setView(input)
                .setPositiveButton("Pair", (d, w) -> {
                    String code = input.getText().toString();
                    Toast.makeText(this, "Pairing…", Toast.LENGTH_SHORT).show();
                    background.execute(() -> {
                        String problem = LaptopConnection.pair(this, code);
                        if (problem == null) Syncer.syncNow(getApplicationContext());
                        handler.post(() -> {
                            if (problem == null) {
                                Toast.makeText(this, "Paired! Only your devices can use the app now.",
                                        Toast.LENGTH_LONG).show();
                            } else {
                                new AlertDialog.Builder(this).setTitle("Couldn't pair")
                                        .setMessage(problem).setPositiveButton("OK", null).show();
                            }
                            updateScreen();
                        });
                    });
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    /** Deletes the audio of all finished lectures on the laptop (notes are kept). */
    private void freeUpSpace() {
        background.execute(() -> {
            String laptop = LaptopConnection.find(this);
            String message;
            if (laptop == null) {
                message = "Connect to the laptop first.";
            } else {
                try {
                    JSONObject info = new JSONObject(LaptopConnection.get(laptop + "/api/storage"));
                    message = info.optInt("recordings") + " recording(s) on the laptop use "
                            + info.optDouble("audio_mb") + " MB.";
                } catch (Exception e) {
                    message = "Couldn't reach the laptop.";
                }
            }
            final String text = message;
            final boolean online = laptop != null;
            handler.post(() -> {
                AlertDialog.Builder box = new AlertDialog.Builder(this).setTitle("Free up space").setMessage(
                        text + (online ? "\n\nDelete the audio of all finished lectures? "
                                + "Notes, transcripts and flashcards are kept." : ""));
                if (online) {
                    box.setPositiveButton("Delete audio", (d, w) -> background.execute(() -> {
                        try {
                            LaptopConnection.Answer a = LaptopConnection.postJson(laptop + "/api/storage/free", "{}");
                            JSONObject result = new JSONObject(a.body);
                            handler.post(() -> Toast.makeText(this, "Freed " + result.optDouble("freed_mb")
                                    + " MB on the laptop", Toast.LENGTH_LONG).show());
                        } catch (Exception e) {
                            handler.post(() -> Toast.makeText(this, "Couldn't reach the laptop",
                                    Toast.LENGTH_LONG).show());
                        }
                    }));
                }
                box.setNegativeButton(online ? "Cancel" : "OK", null).show();
            });
        });
    }

    // ====================================================================
    //  SMALL HELPERS
    // ====================================================================

    private void showMessage(String text) {
        messageText.setText(text);
    }

    /** join("Database", "2 Dec 2026", "") -> "Database · 2 Dec 2026" */
    private static String join(String... parts) {
        StringBuilder sb = new StringBuilder();
        for (String part : parts) {
            if (part == null || part.isEmpty()) continue;
            if (sb.length() > 0) sb.append("  ·  ");
            sb.append(part);
        }
        return sb.toString();
    }

    private String etaLabel(long seconds) {
        if (seconds < 0) return "time unknown";
        if (seconds < 60) return "under a minute";
        long minutes = Math.round(seconds / 60.0);
        if (minutes < 60) return "about " + minutes + " min";
        return "about " + (minutes / 60) + " h " + (minutes % 60) + " min";
    }

    private String readyAt(long secondsFromNow) {
        return DateFormat.getTimeInstance(DateFormat.SHORT)
                .format(new Date(System.currentTimeMillis() + secondsFromNow * 1000));
    }

    private String formatDate(long secondsSince1970) {
        return DateFormat.getDateInstance(DateFormat.MEDIUM).format(new Date(secondsSince1970 * 1000));
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override
    protected void onDestroy() {
        background.shutdown();
        super.onDestroy();
    }
}

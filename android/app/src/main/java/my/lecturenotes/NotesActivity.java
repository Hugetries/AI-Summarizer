package my.lecturenotes;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.print.PrintAttributes;
import android.print.PrintManager;
import android.text.Html;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * NOTES SCREEN – one lecture's notes, read from the copy saved on the phone
 * (so reading works offline).
 *
 *   Tabs:   Summary | Topics | Cards | Transcript
 *   Tap a sentence:   ★ highlight it   (and in the transcript: ✎ fix a Whisper mistake)
 *   Menu (⋮):  Rename / subject · Share · Save as PDF · Re-do in another language ·
 *              Delete recording (free space) · Delete lecture
 *
 * Changes (stars, fixes, rename...) are made by the laptop, so they need the
 * laptop to be connected. The laptop sends back the updated notes, which we save.
 */
public class NotesActivity extends Activity {

    public static final String EXTRA_ID = "lecture_id";
    public static final String EXTRA_JUMP_TO = "jump_to";   // from search: scroll to this time

    private ScrollView scroll;
    private LinearLayout page;
    private String lectureId;
    private JSONObject lecture;
    private String tab = "summary";
    private double jumpTo = -1;
    private WebView pdfMaker;    // kept here so it isn't thrown away while printing
    private final Handler handler = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.WHITE);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(18), dp(12), dp(18), dp(40));
        scroll.addView(page);
        setContentView(scroll);

        lectureId = getIntent().getStringExtra(EXTRA_ID);
        jumpTo = getIntent().getDoubleExtra(EXTRA_JUMP_TO, -1);
        if (jumpTo >= 0) tab = "transcript";
        lecture = (lectureId == null) ? null : LectureStore.loadNotes(this, lectureId);
        render();
    }

    // =====================================================================
    //  DRAWING THE PAGE
    // =====================================================================

    private void render() {
        page.removeAllViews();
        if (lecture == null) {
            addText("Notes not found.", 16, false, "#17181C");
            return;
        }
        String title = lecture.optString("title", "Lecture");
        setTitle(title);

        // ---- Heading ----
        addText(title, 22, true, "#17181C");
        String subject = lecture.optString("subject", "");
        String info = (subject.isEmpty() ? "" : subject + " · ")
                + lengthLabel(lecture)
                + (unit().isEmpty() ? " · " + languageName(lecture.optString("language", "auto"))
                   + (lecture.optBoolean("has_audio", true) ? "" : " · recording deleted") : "");
        addText(info, 13, false, "#6B7280");

        // ---- Tabs ----
        LinearLayout tabs = new LinearLayout(this);
        tabs.setOrientation(LinearLayout.HORIZONTAL);
        tabs.setPadding(0, dp(12), 0, dp(4));
        addTab(tabs, "summary", "Summary");
        addTab(tabs, "topics", "Topics");
        addTab(tabs, "cards", "Cards (" + length(lecture.optJSONArray("flashcards")) + ")");
        addTab(tabs, "transcript", "Transcript");
        page.addView(tabs);

        switch (tab) {
            case "topics":     showTopics(); break;
            case "cards":      showFlashcards(); break;
            case "transcript": showTranscript(); break;
            default:           showSummary(); break;
        }
    }

    private void addTab(LinearLayout tabs, String key, String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(13);
        button.setTypeface(null, key.equals(tab) ? Typeface.BOLD : Typeface.NORMAL);
        button.setTextColor(Color.parseColor(key.equals(tab) ? "#17181C" : "#8A8F98"));
        button.setBackgroundColor(key.equals(tab) ? Color.parseColor("#F1F2F5") : Color.TRANSPARENT);
        button.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        button.setOnClickListener(v -> {
            tab = key;
            jumpTo = -1;
            render();
            scroll.scrollTo(0, 0);
        });
        tabs.addView(button);
    }

    // ---- Summary tab ----
    private void showSummary() {
        JSONArray keywords = lecture.optJSONArray("keywords");
        if (keywords != null && keywords.length() > 0) {
            addHeading("Keywords");
            StringBuilder words = new StringBuilder();
            for (int i = 0; i < keywords.length(); i++) {
                if (i > 0) words.append("  ·  ");
                words.append(keywords.optString(i));
            }
            addText(words.toString(), 15, false, "#4F46E5");
        }

        addHeading("Summary");
        addSentences(lecture.optJSONArray("summary"));

        JSONArray flagged = lecture.optJSONArray("flagged");
        if (length(flagged) > 0) {
            addHeading("⭐ Lecturer said these are important");
            addSentences(flagged);
        }

        addHeading("★ My highlights");
        JSONArray starred = lecture.optJSONArray("starred");
        if (length(starred) > 0) {
            addSentences(starred);
        } else {
            addText("Tap any sentence and choose \"Highlight\" to keep it here.", 14, false, "#6B7280");
        }
    }

    // ---- Topics tab ----
    private void showTopics() {
        JSONArray sections = lecture.optJSONArray("sections");
        if (length(sections) <= 1) {
            addText("This lecture seems to stay on one topic (or is too short to split).", 14, false, "#6B7280");
        }
        for (int i = 0; i < length(sections); i++) {
            JSONObject topic = sections.optJSONObject(i);
            if (topic == null) continue;
            addHeading((i + 1) + ". " + topic.optString("name")
                    + "   (from " + posLabel(topic.optDouble("start", 0), unit()) + ")");
            addSentences(topic.optJSONArray("points"));
        }
    }

    // ---- Flashcards tab: tap a card to see the answer ----
    private void showFlashcards() {
        JSONArray cards = lecture.optJSONArray("flashcards");
        if (length(cards) == 0) {
            addText("No flashcards in this lecture. They're made when the lecturer says things like "
                    + "\"X is defined as…\", \"X means…\", \"X refers to…\" or \"X ialah…\".", 14, false, "#6B7280");
            return;
        }
        addText("Tap a card to see the answer.", 14, false, "#6B7280");
        for (int i = 0; i < cards.length(); i++) {
            JSONObject card = cards.optJSONObject(i);
            if (card == null) continue;
            String question = card.optString("question");
            String answer = card.optString("answer");

            TextView view = addText("Q:  " + question, 16, true, "#17181C");
            view.setBackgroundResource(R.drawable.chip);
            view.setPadding(dp(14), dp(14), dp(14), dp(14));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            params.topMargin = dp(10);
            view.setLayoutParams(params);
            view.setTextIsSelectable(false);
            final boolean[] showing = {false};
            view.setOnClickListener(v -> {
                showing[0] = !showing[0];
                view.setText(showing[0] ? "Q:  " + question + "\n\nA:  " + answer : "Q:  " + question);
            });
        }
    }

    // ---- Transcript tab: tap a line to highlight or fix it ----
    private void showTranscript() {
        addText("Tap a line to highlight it or fix a mistake. The summary updates by itself.", 13, false, "#6B7280");
        JSONArray transcript = lecture.optJSONArray("transcript");
        View jumpTarget = null;
        for (int i = 0; i < length(transcript); i++) {
            JSONArray item = transcript.optJSONArray(i);
            if (item == null) continue;
            double time = item.optDouble(0, 0);
            TextView line = addSentence(time, item.optString(1, ""), i);
            if (jumpTo >= 0 && Math.abs(time - jumpTo) < 0.01) {
                line.setBackgroundColor(Color.parseColor("#FFF6C7"));   // the search result
                jumpTarget = line;
            }
        }
        if (jumpTarget != null) {
            final View target = jumpTarget;
            target.post(() -> scroll.scrollTo(0, Math.max(0, target.getTop() - dp(120))));
        }
    }

    // =====================================================================
    //  SENTENCES (tap = highlight / fix)
    // =====================================================================

    /** Each item looks like [12.5, "Sentence"] */
    private void addSentences(JSONArray items) {
        for (int i = 0; i < length(items); i++) {
            JSONArray item = items.optJSONArray(i);
            if (item != null) addSentence(item.optDouble(0, 0), item.optString(1, ""), -1);
        }
    }

    /** transcriptIndex = which transcript line this is (-1 if it's not in the transcript tab) */
    private TextView addSentence(double time, String text, int transcriptIndex) {
        String star = isStarred(text) ? "  ★" : "";
        TextView line = addText(posLabel(time, unit()) + "   " + text + star, 15, false, "#17181C");
        line.setLineSpacing(0, 1.2f);
        line.setPadding(dp(4), dp(6), dp(4), dp(6));
        line.setTextIsSelectable(false);
        line.setOnClickListener(v -> sentenceMenu(time, text, transcriptIndex));
        return line;
    }

    private boolean isStarred(String text) {
        JSONArray starred = lecture.optJSONArray("starred");
        for (int i = 0; i < length(starred); i++) {
            JSONArray item = starred.optJSONArray(i);
            if (item != null && text.equals(item.optString(1))) return true;
        }
        return false;
    }

    private void sentenceMenu(double time, String text, int transcriptIndex) {
        String starLabel = isStarred(text) ? "☆ Remove highlight" : "★ Highlight";
        String[] choices = transcriptIndex >= 0
                ? new String[]{starLabel, "✎ Fix this line", "Copy"}
                : new String[]{starLabel, "Copy"};
        new AlertDialog.Builder(this)
                .setItems(choices, (dialog, which) -> {
                    String choice = choices[which];
                    if (choice.equals(starLabel)) {
                        JSONObject body = new JSONObject();
                        try {
                            body.put("time", time);
                            body.put("text", text);
                        } catch (Exception ignored) {
                        }
                        changeOnLaptop("/star", body.toString(), null);
                    } else if (choice.startsWith("✎")) {
                        fixLine(transcriptIndex, text);
                    } else {
                        android.content.ClipboardManager clipboard = getSystemService(android.content.ClipboardManager.class);
                        clipboard.setPrimaryClip(android.content.ClipData.newPlainText("sentence", text));
                        Toast.makeText(this, "Copied", Toast.LENGTH_SHORT).show();
                    }
                })
                .show();
    }

    private void fixLine(int index, String oldText) {
        EditText input = new EditText(this);
        input.setText(oldText);
        new AlertDialog.Builder(this)
                .setTitle("Fix this line")
                .setMessage("Leave it empty to remove the line.")
                .setView(input)
                .setPositiveButton("Save", (d, w) -> {
                    JSONObject body = new JSONObject();
                    try {
                        body.put("index", index);
                        body.put("text", input.getText().toString());
                    } catch (Exception ignored) {
                    }
                    changeOnLaptop("/edit_line", body.toString(), "Saved – summary updated");
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    // =====================================================================
    //  MENU (⋮)
    // =====================================================================

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        if (lecture == null) return false;
        menu.add("Rename / subject");
        menu.add("Share");
        menu.add("Save as PDF");
        if (lecture.optBoolean("has_audio", true)) {
            menu.add("Re-do in another language");
            menu.add("Delete recording (free space)");
        }
        menu.add("Delete lecture");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        String choice = item.getTitle() == null ? "" : item.getTitle().toString();
        switch (choice) {
            case "Rename / subject":               rename(); break;
            case "Share":                          share(); break;
            case "Save as PDF":                    savePdf(); break;
            case "Re-do in another language":      redo(); break;
            case "Delete recording (free space)":  deleteRecording(); break;
            case "Delete lecture":                 deleteLecture(); break;
            default: return super.onOptionsItemSelected(item);
        }
        return true;
    }

    private void rename() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        EditText titleBox = new EditText(this);
        titleBox.setHint("Lecture name");
        titleBox.setText(lecture.optString("title"));
        EditText subjectBox = new EditText(this);
        subjectBox.setHint("Subject (optional)");
        subjectBox.setText(lecture.optString("subject"));
        box.addView(titleBox);
        box.addView(subjectBox);

        new AlertDialog.Builder(this)
                .setTitle("Rename")
                .setView(box)
                .setPositiveButton("Save", (d, w) -> {
                    JSONObject body = new JSONObject();
                    try {
                        body.put("title", titleBox.getText().toString());
                        body.put("subject", subjectBox.getText().toString());
                    } catch (Exception ignored) {
                    }
                    changeOnLaptop("/update", body.toString(), "Saved");
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void redo() {
        String[] labels = {"Auto (detect by itself)", "English", "Bahasa Melayu"};
        String[] codes = {"auto", "en", "ms"};
        new AlertDialog.Builder(this)
                .setTitle("Listen again in which language?")
                .setItems(labels, (d, which) ->
                        changeOnLaptop("/redo", "{\"language\":\"" + codes[which] + "\"}",
                                "Started. You'll be notified when it's ready."))
                .show();
    }

    private void deleteRecording() {
        new AlertDialog.Builder(this)
                .setTitle("Delete the recording?")
                .setMessage("Frees up space on the laptop. Notes, transcript and flashcards stay, "
                        + "but you can't re-do it in another language afterwards.")
                .setPositiveButton("Delete recording", (d, w) -> changeOnLaptop("/delete_audio", "{}", "Recording deleted"))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void deleteLecture() {
        new AlertDialog.Builder(this)
                .setTitle("Delete this lecture?")
                .setMessage("The recording, transcript and summary will be deleted on the phone "
                        + "and on the laptop. This can't be undone.")
                .setPositiveButton("Delete", (dialog, which) -> {
                    LectureStore.markDeleted(this, lectureId);
                    final Context appContext = getApplicationContext();
                    new Thread(() -> Syncer.syncNow(appContext)).start();
                    SyncJobService.schedule(appContext);
                    finish();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    // =====================================================================
    //  SHARE + PDF
    // =====================================================================

    /** Sends the notes as text to WhatsApp, Gmail, Google Drive, Notes... */
    private void share() {
        StringBuilder text = new StringBuilder();
        text.append(lecture.optString("title")).append("\n");
        if (!lecture.optString("subject").isEmpty()) text.append(lecture.optString("subject")).append("\n");
        appendList(text, "SUMMARY", lecture.optJSONArray("summary"));
        appendList(text, "IMPORTANT", lecture.optJSONArray("flagged"));
        appendList(text, "MY HIGHLIGHTS", lecture.optJSONArray("starred"));
        JSONArray cards = lecture.optJSONArray("flashcards");
        if (length(cards) > 0) {
            text.append("\nFLASHCARDS\n");
            for (int i = 0; i < cards.length(); i++) {
                JSONObject c = cards.optJSONObject(i);
                if (c != null) text.append("Q: ").append(c.optString("question"))
                        .append("\nA: ").append(c.optString("answer")).append("\n\n");
            }
        }

        Intent send = new Intent(Intent.ACTION_SEND);
        send.setType("text/plain");
        send.putExtra(Intent.EXTRA_SUBJECT, lecture.optString("title"));
        send.putExtra(Intent.EXTRA_TEXT, text.toString());
        startActivity(Intent.createChooser(send, "Share notes"));
    }

    private void appendList(StringBuilder text, String heading, JSONArray items) {
        if (length(items) == 0) return;
        text.append("\n").append(heading).append("\n");
        for (int i = 0; i < items.length(); i++) {
            JSONArray item = items.optJSONArray(i);
            if (item != null) text.append("• ").append(item.optString(1)).append("\n");
        }
    }

    /**
     * Save as PDF: we build a simple web page of the notes, then hand it to
     * Android's printing system – choose "Save as PDF" as the printer.
     */
    private void savePdf() {
        StringBuilder html = new StringBuilder("<html><head><meta charset='utf-8'><style>"
                + "body{font-family:serif;font-size:12pt;line-height:1.45;margin:24px}"
                + "h1{font-size:20pt;margin-bottom:0} h2{font-size:14pt;border-bottom:1px solid #ccc;margin-top:22px}"
                + ".t{color:#888;font-size:9pt;font-family:monospace} .meta{color:#666}"
                + ".card{border:1px solid #ccc;border-radius:6px;padding:6px 10px;margin:6px 0}"
                + "</style></head><body>");
        html.append("<h1>").append(esc(lecture.optString("title"))).append("</h1>");
        html.append("<div class='meta'>").append(esc(lecture.optString("subject"))).append("</div>");
        JSONArray keywords = lecture.optJSONArray("keywords");
        if (length(keywords) > 0) {
            html.append("<h2>Keywords</h2><p>");
            for (int i = 0; i < keywords.length(); i++) html.append(i > 0 ? " · " : "").append(esc(keywords.optString(i)));
            html.append("</p>");
        }
        htmlList(html, "Summary", lecture.optJSONArray("summary"));
        htmlList(html, "Lecturer said these are important", lecture.optJSONArray("flagged"));
        htmlList(html, "My highlights", lecture.optJSONArray("starred"));
        JSONArray sections = lecture.optJSONArray("sections");
        if (length(sections) > 1) {
            html.append("<h2>By topic</h2>");
            for (int i = 0; i < sections.length(); i++) {
                JSONObject topic = sections.optJSONObject(i);
                if (topic == null) continue;
                html.append("<h3>").append(i + 1).append(". ").append(esc(topic.optString("name"))).append("</h3><ul>");
                JSONArray points = topic.optJSONArray("points");
                for (int j = 0; j < length(points); j++) {
                    html.append("<li>").append(esc(points.optJSONArray(j).optString(1))).append("</li>");
                }
                html.append("</ul>");
            }
        }
        JSONArray cards = lecture.optJSONArray("flashcards");
        if (length(cards) > 0) {
            html.append("<h2>Flashcards</h2>");
            for (int i = 0; i < cards.length(); i++) {
                JSONObject c = cards.optJSONObject(i);
                if (c != null) html.append("<div class='card'><b>").append(esc(c.optString("question")))
                        .append("</b><br>").append(esc(c.optString("answer"))).append("</div>");
            }
        }
        html.append("</body></html>");

        String jobName = lecture.optString("title", "Lecture notes");
        pdfMaker = new WebView(this);
        pdfMaker.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                PrintManager printer = getSystemService(PrintManager.class);
                printer.print(jobName, view.createPrintDocumentAdapter(jobName),
                        new PrintAttributes.Builder().build());
            }
        });
        pdfMaker.loadDataWithBaseURL(null, html.toString(), "text/html", "UTF-8", null);
        Toast.makeText(this, "Choose \"Save as PDF\" as the printer", Toast.LENGTH_LONG).show();
    }

    private void htmlList(StringBuilder html, String heading, JSONArray items) {
        if (length(items) == 0) return;
        html.append("<h2>").append(heading).append("</h2><ul>");
        for (int i = 0; i < items.length(); i++) {
            JSONArray item = items.optJSONArray(i);
            if (item == null) continue;
            html.append("<li><span class='t'>").append(posLabel(item.optDouble(0, 0), unit()))
                .append("</span> ").append(esc(item.optString(1))).append("</li>");
        }
        html.append("</ul>");
    }

    private static String esc(String text) {
        return Html.escapeHtml(text == null ? "" : text);
    }

    // =====================================================================
    //  CHANGES ARE DONE BY THE LAPTOP
    // =====================================================================

    /**
     * Sends a change to the laptop, e.g. "/star". The laptop answers with the
     * updated lecture, which we save on the phone and show.
     */
    private void changeOnLaptop(String action, String jsonBody, String doneMessage) {
        Toast.makeText(this, "Sending to laptop…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            String laptop = LaptopConnection.find(this);
            if (laptop == null) {
                String why = LaptopConnection.notPaired
                        ? "This phone isn't paired with your laptop. Pair it on the main screen first."
                        : "The laptop isn't connected. Changes are made on the laptop – try again when it's on.";
                handler.post(() -> Toast.makeText(this, why, Toast.LENGTH_LONG).show());
                return;
            }
            try {
                LaptopConnection.Answer answer = LaptopConnection.postJson(
                        laptop + "/api/lecture/" + lectureId + action, jsonBody);
                JSONObject reply = new JSONObject(answer.body.isEmpty() ? "{}" : answer.body);
                if (answer.code != 200) {
                    String why = reply.optString("message", "The laptop said no (" + answer.code + ").");
                    handler.post(() -> Toast.makeText(this, why, Toast.LENGTH_LONG).show());
                    return;
                }
                if (reply.has("transcript")) {          // the laptop sent the updated lecture
                    LectureStore.saveNotes(this, lectureId, answer.body);
                    handler.post(() -> {
                        lecture = reply;
                        render();
                        invalidateOptionsMenu();
                        if (doneMessage != null) Toast.makeText(this, doneMessage, Toast.LENGTH_SHORT).show();
                    });
                } else {                                 // e.g. "redo" – it's being made again
                    SyncJobService.schedule(getApplicationContext());
                    handler.post(() -> {
                        if (doneMessage != null) Toast.makeText(this, doneMessage, Toast.LENGTH_LONG).show();
                        finish();
                    });
                }
            } catch (Exception e) {
                handler.post(() -> Toast.makeText(this, "Couldn't reach the laptop.", Toast.LENGTH_LONG).show());
            }
        }).start();
    }

    // =====================================================================
    //  SMALL HELPERS
    // =====================================================================

    private void addHeading(String text) {
        TextView heading = addText(text, 17, true, "#17181C");
        heading.setPadding(0, dp(18), 0, dp(4));
    }

    private TextView addText(String text, int sizeSp, boolean bold, String color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(sizeSp);
        view.setTextColor(Color.parseColor(color));
        view.setTextIsSelectable(true);
        if (bold) view.setTypeface(null, Typeface.BOLD);
        page.addView(view);
        return view;
    }

    private static int length(JSONArray array) {
        return array == null ? 0 : array.length();
    }

    private static String languageName(String code) {
        switch (code) {
            case "en": return "English";
            case "ms": return "Bahasa Melayu";
            default:   return "Language: auto";
        }
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    /** "Slide"/"Page"/"Part" for slides, PDF and Word files – "" for recordings */
    private String unit() {
        return lecture == null ? "" : lecture.optString("unit", "");
    }

    /** Recordings show a time ("12:30"), documents show where it is ("Slide 12") */
    public static String posLabel(double time, String unit) {
        if (unit == null || unit.isEmpty()) return timeLabel((long) time);
        return unit + " " + Math.round(time);
    }

    /** "45 min" for a recording, "PPTX · 66 slides" for a document */
    public static String lengthLabel(JSONObject lecture) {
        String unit = lecture.optString("unit", "");
        if (unit.isEmpty()) return Math.round(lecture.optDouble("duration", 0) / 60) + " min";
        int units = lecture.optInt("units", 0);
        return lecture.optString("file_type", "") + " · " + units + " "
                + unit.toLowerCase(java.util.Locale.US) + (units == 1 ? "" : "s");
    }

    /** 75 -> "01:15"   3725 -> "1:02:05" */
    public static String timeLabel(long seconds) {
        long h = seconds / 3600;
        long m = (seconds % 3600) / 60;
        long s = seconds % 60;
        if (h > 0) return String.format(java.util.Locale.US, "%d:%02d:%02d", h, m, s);
        return String.format(java.util.Locale.US, "%02d:%02d", m, s);
    }
}

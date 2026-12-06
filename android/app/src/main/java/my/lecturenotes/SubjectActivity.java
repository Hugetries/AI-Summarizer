package my.lecturenotes;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * SUBJECT OVERVIEW – everything about one subject on one page (works offline):
 *   numbers (lectures, minutes, flashcards learned/due) + Quiz button
 *   lectures in order · main keywords · everything flagged important ·
 *   my highlights · topics covered
 * Tap a lecture or a sentence to open it.
 */
public class SubjectActivity extends Activity {

    public static final String EXTRA_SUBJECT = "subject";

    private LinearLayout page;
    private String subject;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        subject = getIntent().getStringExtra(EXTRA_SUBJECT);
        if (subject == null) subject = "";

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.WHITE);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(18), dp(12), dp(18), dp(40));
        scroll.addView(page);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        render();   // redraw when coming back from a quiz (numbers change)
    }

    private void render() {
        page.removeAllViews();
        String name = subject.equals("__none__") ? "No subject" : subject;
        setTitle(name);
        List<JSONObject> lectures = LectureStore.allNotes(this, subject);

        addText("📚 " + name, 22, true, "#17181C");

        // ---- Numbers ----
        double seconds = 0;
        for (JSONObject l : lectures) seconds += l.optDouble("duration", 0);
        int[] quiz = QuizActivity.counts(QuizActivity.loadCards(this, subject));
        addText(lectures.size() + " lectures  ·  " + Math.round(seconds / 60) + " min  ·  "
                + quiz[0] + " flashcards (" + quiz[2] + " learned, " + quiz[1] + " due)", 14, false, "#6B7280");

        Button quizButton = new Button(this);
        quizButton.setText("🧠 Quiz this subject");
        quizButton.setAllCaps(false);
        quizButton.setTextColor(Color.WHITE);
        quizButton.setBackgroundResource(R.drawable.button_accent);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(52));
        params.topMargin = dp(12);
        quizButton.setLayoutParams(params);
        quizButton.setOnClickListener(v -> {
            Intent intent = new Intent(this, QuizActivity.class);
            intent.putExtra(QuizActivity.EXTRA_SUBJECT, subject);
            startActivity(intent);
        });
        page.addView(quizButton);

        // ---- Lectures in order ----
        addHeading("Lectures");
        DateFormat date = DateFormat.getDateInstance(DateFormat.MEDIUM);
        for (int i = 0; i < lectures.size(); i++) {
            JSONObject l = lectures.get(i);
            TextView row = addText((i + 1) + ". " + l.optString("title") + "\n"
                    + date.format(new Date((long) (l.optDouble("created", 0) * 1000))) + " · "
                    + NotesActivity.lengthLabel(l), 15, false, "#17181C");
            row.setPadding(0, dp(6), 0, dp(6));
            String id = l.optString("id");
            row.setOnClickListener(v -> openLecture(id, -1));
        }

        // ---- Keywords across the subject: high up in many lectures = more important ----
        Map<String, Integer> score = new HashMap<>();
        for (JSONObject l : lectures) {
            JSONArray keywords = l.optJSONArray("keywords");
            int n = keywords == null ? 0 : keywords.length();
            for (int i = 0; i < n; i++) score.merge(keywords.optString(i), n - i, Integer::sum);
        }
        List<String> top = new ArrayList<>(score.keySet());
        top.sort((a, b) -> score.get(b) - score.get(a));
        if (!top.isEmpty()) {
            addHeading("Main keywords");
            addText(String.join("  ·  ", top.subList(0, Math.min(25, top.size()))), 15, false, "#4F46E5");
        }

        // ---- Sentences from every lecture ----
        addHeading("⭐ Everything the lecturer said is important");
        if (!addSentencesFrom(lectures, "flagged")) addText("Nothing flagged yet.", 14, false, "#6B7280");
        addHeading("★ My highlights");
        if (!addSentencesFrom(lectures, "starred")) {
            addText("No highlights yet – star sentences inside a lecture.", 14, false, "#6B7280");
        }

        // ---- Topics ----
        addHeading("Topics covered");
        for (JSONObject l : lectures) {
            JSONArray sections = l.optJSONArray("sections");
            for (int i = 0; sections != null && i < sections.length(); i++) {
                JSONObject topic = sections.optJSONObject(i);
                if (topic == null) continue;
                double start = topic.optDouble("start", 0);
                TextView row = addText(NotesActivity.posLabel(start, l.optString("unit", "")) + "   " + topic.optString("name")
                        + "  — " + l.optString("title"), 14, false, "#17181C");
                row.setPadding(0, dp(4), 0, dp(4));
                String id = l.optString("id");
                row.setOnClickListener(v -> openLecture(id, start));
            }
        }
    }

    /** Adds every [time, sentence] in `field` from each lecture. Returns false if there were none. */
    private boolean addSentencesFrom(List<JSONObject> lectures, String field) {
        boolean any = false;
        for (JSONObject l : lectures) {
            JSONArray items = l.optJSONArray(field);
            for (int i = 0; items != null && i < items.length(); i++) {
                JSONArray item = items.optJSONArray(i);
                if (item == null) continue;
                double time = item.optDouble(0, 0);
                TextView row = addText("•  " + item.optString(1) + "  — " + l.optString("title"), 15, false, "#17181C");
                row.setPadding(0, dp(4), 0, dp(4));
                String id = l.optString("id");
                row.setOnClickListener(v -> openLecture(id, time));
                any = true;
            }
        }
        return any;
    }

    private void openLecture(String id, double jumpTo) {
        Intent intent = new Intent(this, NotesActivity.class);
        intent.putExtra(NotesActivity.EXTRA_ID, id);
        if (jumpTo >= 0) intent.putExtra(NotesActivity.EXTRA_JUMP_TO, jumpTo);
        startActivity(intent);
    }

    private void addHeading(String text) {
        addText(text, 17, true, "#17181C").setPadding(0, dp(18), 0, dp(4));
    }

    private TextView addText(String text, int size, boolean bold, String color) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(size);
        v.setTextColor(Color.parseColor(color));
        if (bold) v.setTypeface(null, Typeface.BOLD);
        page.addView(v);
        return v;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}

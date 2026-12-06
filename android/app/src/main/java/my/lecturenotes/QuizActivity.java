package my.lecturenotes;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * QUIZ – go through flashcards, works offline.
 *
 * "Spaced repetition": every card sits in a box from 0 to 5.
 *    ✓ I knew it  -> up one box   -> comes back LATER (1 day, 3 days, 1 week, 2 weeks, 1 month)
 *    ✗ Not yet    -> back to box 0 -> comes back at the end of this quiz, and again soon
 * So you spend your time on the cards you don't know yet.
 *
 * The phone keeps its own progress (in quiz.json), separate from the laptop's.
 */
public class QuizActivity extends Activity {

    public static final String EXTRA_SUBJECT = "subject";   // "" = all subjects
    private static final int[] WAIT_DAYS = {0, 1, 3, 7, 14, 30};

    /** One flashcard in the quiz. */
    static class Card {
        String key, question, answer, lecture, unit;
        double time;
        int box;
        double due;
        boolean again;
    }

    private String subject;
    private List<Card> cards = new ArrayList<>();
    private int index = 0, right = 0, wrong = 0;
    private LinearLayout page;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        subject = getIntent().getStringExtra(EXTRA_SUBJECT);
        if (subject == null) subject = "";
        setTitle("Quiz · " + (subject.isEmpty() ? "all subjects" : subject.equals("__none__") ? "no subject" : subject));

        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(20), dp(24), dp(20), dp(24));
        page.setBackgroundColor(Color.parseColor("#F6F7F9"));
        setContentView(page);
        start(false);
    }

    // ------------------------------------------------------------- choosing cards

    /** All cards for this subject, with their progress. */
    static List<Card> loadCards(Context context, String subject) {
        JSONObject progress = loadProgress(context);
        List<Card> result = new ArrayList<>();
        for (JSONObject lecture : LectureStore.allNotes(context, subject)) {
            JSONArray flashcards = lecture.optJSONArray("flashcards");
            if (flashcards == null) continue;
            for (int i = 0; i < flashcards.length(); i++) {
                JSONObject f = flashcards.optJSONObject(i);
                if (f == null) continue;
                Card card = new Card();
                card.question = f.optString("question");
                card.answer = f.optString("answer");
                card.time = f.optDouble("time", 0);
                card.lecture = lecture.optString("title");
                card.unit = lecture.optString("unit", "");
                card.key = lecture.optString("id") + "|" + card.question;
                JSONObject state = progress.optJSONObject(card.key);
                card.box = state == null ? 0 : state.optInt("box", 0);
                card.due = state == null ? 0 : state.optDouble("due", 0);
                result.add(card);
            }
        }
        return result;
    }

    /** [total, due now, learned (box 3+)] */
    static int[] counts(List<Card> all) {
        double now = System.currentTimeMillis() / 1000.0;
        int due = 0, learned = 0;
        for (Card c : all) {
            if (c.due <= now) due++;
            if (c.box >= 3) learned++;
        }
        return new int[]{all.size(), due, learned};
    }

    private void start(boolean practiseAll) {
        List<Card> all = loadCards(this, subject);
        double now = System.currentTimeMillis() / 1000.0;
        cards = new ArrayList<>();
        for (Card c : all) {
            if (practiseAll || c.due <= now) cards.add(c);
        }
        Collections.shuffle(cards);
        cards.sort((a, b) -> Integer.compare(a.box, b.box));   // weakest first
        if (cards.size() > 20) cards = new ArrayList<>(cards.subList(0, 20));
        index = 0;
        right = 0;
        wrong = 0;

        if (cards.isEmpty()) {
            int[] c = counts(all);
            page.removeAllViews();
            if (c[0] == 0) {
                bigText("No flashcards yet", 22, true);
                smallText("Flashcards are made from definitions the lecturer says out loud, "
                        + "like \"X is defined as…\" or \"X ialah…\".");
            } else {
                bigText("🎉 Nothing due right now", 22, true);
                smallText("You've reviewed everything that's due. " + c[2] + " of " + c[0] + " cards learned.");
                button("Practise all " + c[0] + " cards anyway", "#4F46E5", Color.WHITE, () -> start(true));
            }
            return;
        }
        showCard();
    }

    // ---------------------------------------------------------------- one card

    private void showCard() {
        Card card = cards.get(index);
        page.removeAllViews();
        smallText("Card " + (index + 1) + " of " + cards.size() + "   ·   ✓ " + right + "   ✗ " + wrong);
        TextView question = bigText(card.question, 22, true);
        question.setPadding(0, dp(40), 0, dp(10));
        TextView answer = bigText(card.answer, 18, false);
        answer.setTextColor(Color.parseColor("#1D6B34"));
        answer.setVisibility(android.view.View.GONE);
        TextView from = smallText(card.lecture + " · " + NotesActivity.posLabel(card.time, card.unit));
        from.setPadding(0, dp(16), 0, dp(30));

        Button reveal = button("Show answer", "#4F46E5", Color.WHITE, null);
        reveal.setOnClickListener(v -> {
            answer.setVisibility(android.view.View.VISIBLE);
            page.removeView(reveal);
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.addView(makeButton("✗  Didn't know", "#FDE0E0", Color.parseColor("#9B1C1C"), () -> answer(false), true));
            row.addView(makeButton("✓  Knew it", "#DDF5E3", Color.parseColor("#1D6B34"), () -> answer(true), true));
            page.addView(row);
        });
    }

    private void answer(boolean correct) {
        Card card = cards.get(index);
        saveAnswer(this, card.key, card.box, correct);
        if (correct) {
            right++;
        } else {
            wrong++;
            if (!card.again) {          // ask it once more at the end
                Card again = new Card();
                again.key = card.key; again.question = card.question; again.answer = card.answer;
                again.lecture = card.lecture; again.unit = card.unit; again.time = card.time; again.box = 0; again.again = true;
                cards.add(again);
            }
        }
        index++;
        if (index < cards.size()) {
            showCard();
            return;
        }
        // Finished
        page.removeAllViews();
        bigText("Done! 🎉", 24, true).setPadding(0, dp(40), 0, dp(8));
        bigText("✓ " + right + " knew it   ·   ✗ " + wrong + " not yet", 17, false);
        smallText("Cards you knew come back in a few days. The others come back sooner.").setPadding(0, dp(10), 0, dp(30));
        button("Quiz again", "#E8EAEF", Color.parseColor("#17181C"), () -> start(false));
        button("Done", "#4F46E5", Color.WHITE, this::finish);
    }

    // ------------------------------------------------------------- saving progress

    private static File progressFile(Context context) {
        return new File(context.getFilesDir(), "quiz.json");
    }

    static JSONObject loadProgress(Context context) {
        try {
            return new JSONObject(LectureStore.readText(progressFile(context)));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    private static void saveAnswer(Context context, String key, int box, boolean correct) {
        int newBox = correct ? Math.min(box + 1, 5) : 0;
        try {
            JSONObject progress = loadProgress(context);
            JSONObject state = new JSONObject();
            state.put("box", newBox);
            state.put("due", System.currentTimeMillis() / 1000.0 + WAIT_DAYS[newBox] * 86400.0);
            progress.put(key, state);
            LectureStore.writeText(progressFile(context), progress.toString());
        } catch (Exception ignored) {
        }
    }

    // ------------------------------------------------------------- small helpers

    private TextView bigText(String text, int size, boolean bold) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(size);
        v.setGravity(Gravity.CENTER_HORIZONTAL);
        v.setTextColor(Color.parseColor("#17181C"));
        if (bold) v.setTypeface(null, Typeface.BOLD);
        page.addView(v);
        return v;
    }

    private TextView smallText(String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(13);
        v.setGravity(Gravity.CENTER_HORIZONTAL);
        v.setTextColor(Color.parseColor("#8A8F98"));
        page.addView(v);
        return v;
    }

    private Button button(String label, String background, int textColor, Runnable onTap) {
        Button b = makeButton(label, background, textColor, onTap, false);
        page.addView(b);
        return b;
    }

    private Button makeButton(String label, String background, int textColor, Runnable onTap, boolean half) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(textColor);
        b.setBackgroundColor(Color.parseColor(background));
        LinearLayout.LayoutParams params = half
                ? new LinearLayout.LayoutParams(0, dp(56), 1)
                : new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(56));
        params.topMargin = dp(8);
        if (half) params.rightMargin = dp(6);
        b.setLayoutParams(params);
        if (onTap != null) b.setOnClickListener(v -> onTap.run());
        return b;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}

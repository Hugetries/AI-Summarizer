package my.lecturenotes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import java.io.File;

/**
 * RECORDING SERVICE – records the lecture in the background.
 *
 * Why a "service"? A normal screen (Activity) is paused when you lock the
 * phone. A "foreground service" keeps running and shows a notification
 * ("Recording lecture…") so Android knows not to stop it.
 *
 * The audio is saved as AAC in an .m4a file: 16,000 samples per second,
 * mono, 32 kbps ≈ 15 MB per hour. That's all Whisper needs for speech.
 *
 * MainActivity controls it by sending one of three commands:
 *   ACTION_START   start recording
 *   ACTION_STOP    stop and keep the recording (it will be sent to the laptop)
 *   ACTION_CANCEL  stop and throw the recording away
 */
public class RecordingService extends Service {

    public static final String ACTION_START = "start";
    public static final String ACTION_STOP = "stop";
    public static final String ACTION_CANCEL = "cancel";
    public static final String EXTRA_TITLE = "title";

    /** Name and subject of the recording in progress (so the screen can show them again) */
    public static String currentTitle = "", currentSubject = "";
    public static final String EXTRA_SUBJECT = "subject";
    public static final String EXTRA_LANGUAGE = "language";

    // The screen reads these to show the timer
    public static volatile boolean isRecording = false;
    public static volatile long startedAtMillis = 0;

    private static final String CHANNEL_ID = "recording";
    private static final int NOTIFICATION_ID = 1;

    private MediaRecorder recorder;
    private File recordingFile;   // rec_<time>.recording  (while recording)
    private File finishedFile;    // rec_<time>.m4a        (after it's stopped)
    private File infoFile;        // rec_<time>.json       (name + date)
    private PowerManager.WakeLock wakeLock;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = (intent == null) ? null : intent.getAction();

        if (ACTION_START.equals(action)) {
            String title = intent.getStringExtra(EXTRA_TITLE);
            String subject = intent.getStringExtra(EXTRA_SUBJECT);
            currentTitle = title == null ? "" : title;          // shown again if the app is reopened
            currentSubject = subject == null ? "" : subject;
            String language = intent.getStringExtra(EXTRA_LANGUAGE);
            startRecording(title == null ? "" : title, subject == null ? "" : subject,
                    language == null ? "auto" : language);
        } else if (ACTION_STOP.equals(action)) {
            // The name/subject can be typed or changed DURING the lecture –
            // what's in the boxes when you press stop is what gets saved
            String title = intent.getStringExtra(EXTRA_TITLE);
            String subject = intent.getStringExtra(EXTRA_SUBJECT);
            if (title != null && infoFile != null) {
                LectureStore.updateRecordingInfo(infoFile, title, subject == null ? "" : subject);
            }
            stopRecording(true);
        } else if (ACTION_CANCEL.equals(action)) {
            stopRecording(false);
        } else {
            stopSelf();
        }
        return START_NOT_STICKY;   // if Android kills the service, don't restart it by itself
    }

    // ------------------------------------------------------------------ START

    private void startRecording(String title, String subject, String language) {
        // 1. Show the notification FIRST (Android requires this within a few seconds)
        showNotification();
        if (isRecording) return;   // already recording

        // 2. Decide the file names. The name starts with the time, e.g. rec_1733021000000
        long now = System.currentTimeMillis();
        File folder = LectureStore.pendingFolder(this);
        String name = "rec_" + now;
        recordingFile = new File(folder, name + ".recording");
        finishedFile = new File(folder, name + ".m4a");
        infoFile = new File(folder, name + ".json");
        LectureStore.saveRecordingInfo(infoFile, title, subject, language, now / 1000);

        // 3. Set up the recorder
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                recorder = new MediaRecorder(this);
            } else {
                recorder = new MediaRecorder();
            }
            recorder.setAudioSource(MediaRecorder.AudioSource.MIC);
            recorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);   // .m4a
            recorder.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
            recorder.setAudioSamplingRate(16000);
            recorder.setAudioChannels(1);
            recorder.setAudioEncodingBitRate(32000);
            recorder.setOutputFile(recordingFile.getAbsolutePath());
            recorder.prepare();
            recorder.start();
        } catch (Exception e) {
            // Microphone busy (e.g. a phone call) or permission missing
            if (recorder != null) recorder.release();
            recorder = null;
            recordingFile.delete();
            infoFile.delete();
            isRecording = false;
            stopEverything();
            return;
        }

        // 4. Keep the processor awake so the recording doesn't pause when the screen is off
        PowerManager power = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LectureNotes:recording");
        wakeLock.acquire(5 * 60 * 60 * 1000L);   // at most 5 hours, just in case

        isRecording = true;
        startedAtMillis = now;
    }

    // ------------------------------------------------------------------- STOP

    private void stopRecording(boolean keep) {
        if (recorder != null) {
            boolean saved = true;
            try {
                recorder.stop();
            } catch (RuntimeException e) {
                saved = false;   // happens if the recording was too short (under ~1 second)
            }
            recorder.release();
            recorder = null;

            if (keep && saved) {
                // ".recording" -> ".m4a" means "finished, ready to send"
                recordingFile.renameTo(finishedFile);
            } else {
                recordingFile.delete();
                infoFile.delete();
            }
        }

        isRecording = false;
        stopEverything();

        // Try to send it to the laptop straight away (on a background thread),
        // and ask Android to keep trying in the background if the laptop is off
        if (keep) {
            final Context appContext = getApplicationContext();
            new Thread(() -> Syncer.syncNow(appContext)).start();
            SyncJobService.schedule(appContext);
        }
    }

    private void stopEverything() {
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        wakeLock = null;
        stopForeground(Service.STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    // ----------------------------------------------------------- NOTIFICATION

    private void showNotification() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID, "Recording", NotificationManager.IMPORTANCE_LOW);
        manager.createNotificationChannel(channel);

        // Tapping the notification opens the app
        Intent openApp = new Intent(this, MainActivity.class);
        PendingIntent tapAction = PendingIntent.getActivity(
                this, 0, openApp, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        Notification notification = new Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Recording lecture…")
                .setContentText("Tap to open Lecture Notes and stop")
                .setContentIntent(tapAction)
                .setOngoing(true)
                .build();

        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
    }

    @Override
    public void onDestroy() {
        // If Android shuts the service down, save what we have
        if (recorder != null) stopRecording(true);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;   // other screens don't connect to us directly; they send commands
    }
}

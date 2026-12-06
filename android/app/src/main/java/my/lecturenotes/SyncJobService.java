package my.lecturenotes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;

import java.util.List;

/**
 * BACKGROUND SYNC – sends recordings to the laptop and fetches new summaries
 * even when the app is closed.
 *
 * Android's "JobScheduler" runs this for us:
 *   - "Soon" job:   right after a recording, and again and again (1 min, 2 min, 3 min...)
 *                   until everything is sent and every summary is back.
 *   - "Every 15 min" job: a safety net that keeps checking, even after a restart.
 *
 * When a summary arrives, you get a notification: "Summary ready: Database Week 5".
 */
public class SyncJobService extends JobService {

    private static final int JOB_SOON = 1;
    private static final int JOB_EVERY_15_MIN = 2;
    private static final String CHANNEL_ID = "summaries";

    /** Call this whenever there's something to send or wait for. */
    public static void schedule(Context context) {
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        ComponentName me = new ComponentName(context, SyncJobService.class);

        // "Soon" job. If the laptop isn't found, Android tries again later:
        // after 1 minute, then 2, then 3... (it stops growing at a few hours)
        JobInfo soon = new JobInfo.Builder(JOB_SOON, me)
                .setMinimumLatency(5_000)                              // wait 5 seconds first
                .setBackoffCriteria(60_000, JobInfo.BACKOFF_POLICY_LINEAR)
                .build();
        scheduler.schedule(soon);

        // "Every 15 minutes" job (15 min is the shortest Android allows)
        if (scheduler.getPendingJob(JOB_EVERY_15_MIN) == null) {
            JobInfo every15 = new JobInfo.Builder(JOB_EVERY_15_MIN, me)
                    .setPeriodic(15 * 60 * 1000)
                    .setPersisted(true)                                // survives a phone restart
                    .build();
            scheduler.schedule(every15);
        }
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        // Network work can't run on the main thread, so use a background thread
        new Thread(() -> {
            Context context = getApplicationContext();
            boolean reachedLaptop = Syncer.syncNow(context);

            if (reachedLaptop) notifyReady(context, Syncer.newlyReady);

            // Still something to do? (recordings or deletions not sent, or the laptop
            // is still making summaries) -> the "soon" job tries again a bit later
            boolean tryAgain = params.getJobId() == JOB_SOON && hasWork(context);
            jobFinished(params, tryAgain);
        }).start();
        return true;   // "still working" – we call jobFinished() when done
    }

    /** Work that's worth retrying for: unsent recordings/deletions or summaries still being made. */
    private static boolean hasWork(Context context) {
        return !LectureStore.listPending(context).isEmpty()
                || !LectureStore.listDeleted(context).isEmpty()
                || Syncer.laptopStillWorking;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return true;   // Android stopped us early (e.g. no network) – please retry
    }

    // ---------------------------------------------------------------- notification

    private static void notifyReady(Context context, List<String> titles) {
        if (titles == null || titles.isEmpty()) return;
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(
                CHANNEL_ID, "Summary ready", NotificationManager.IMPORTANCE_DEFAULT));

        Intent open = new Intent(context, MainActivity.class);
        PendingIntent tap = PendingIntent.getActivity(context, 0, open,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        String text = titles.size() == 1 ? titles.get(0) : titles.size() + " lectures: " + String.join(", ", titles);
        Notification notification = new Notification.Builder(context, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle("Summary ready")
                .setContentText(text)
                .setContentIntent(tap)
                .setAutoCancel(true)
                .build();
        manager.notify(100, notification);
    }
}

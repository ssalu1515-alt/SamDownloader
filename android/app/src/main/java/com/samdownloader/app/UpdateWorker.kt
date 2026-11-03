package com.samdownloader.app

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/**
 * Looks for a new version about twice a day, even when the app isn't open, and posts a
 * notification ("SamDownloader 1.2.4 is ready - tap to update") once per new version.
 * Tapping it opens the app, which shows the update pop-up (see UpdateDialog).
 */
class UpdateWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {

    override suspend fun doWork(): Result {
        val release = Updater.check() ?: return Result.success()
        val prefs = applicationContext.getSharedPreferences("updates", Context.MODE_PRIVATE)
        if (prefs.getString("notified", null) == release.version) return Result.success()
        if (notify(applicationContext, release)) prefs.edit().putString("notified", release.version).apply()
        return Result.success()
    }

    companion object {
        private const val CHANNEL = "updates"
        private const val WORK = "update-check"

        /** Called at app start; keeps one schedule however often the app opens. */
        fun schedule(ctx: Context) {
            val request = PeriodicWorkRequestBuilder<UpdateWorker>(12, TimeUnit.HOURS)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.KEEP, request)
        }

        private fun notify(ctx: Context, release: Updater.Release): Boolean {
            if (Build.VERSION.SDK_INT >= 33 &&
                ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
            ) return false  // try again next time, once notifications are allowed
            val nm = ctx.getSystemService(NotificationManager::class.java)
            if (Build.VERSION.SDK_INT >= 26) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL, "App updates", NotificationManager.IMPORTANCE_DEFAULT))
            }
            val open = PendingIntent.getActivity(
                ctx, 2,
                Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            nm.notify(
                3,
                NotificationCompat.Builder(ctx, CHANNEL)
                    .setSmallIcon(R.drawable.ic_download)
                    .setContentTitle("SamDownloader ${release.version} is ready")
                    .setContentText(release.notes.ifBlank { "Tap to update." })
                    .setStyle(NotificationCompat.BigTextStyle().bigText(release.notes.ifBlank { "Tap to update." }))
                    .setContentIntent(open)
                    .setAutoCancel(true)
                    .build(),
            )
            return true
        }
    }
}

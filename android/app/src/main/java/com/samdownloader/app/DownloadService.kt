package com.samdownloader.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.distinctUntilChangedBy
import kotlinx.coroutines.launch

/** Keeps downloads alive while the app is in the background and shows progress. */
class DownloadService : LifecycleService() {
    private var watcher: Job? = null
    private val nm by lazy { getSystemService(NotificationManager::class.java) }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW)
            )
        }
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0
        ServiceCompat.startForeground(this, PROGRESS_ID, progressNotification(Engine.download.value), type)

        if (watcher == null) {
            watcher = lifecycleScope.launch {
                Engine.download
                    .distinctUntilChangedBy { it.phase to it.percent.toInt() }
                    .collect { s ->
                        if (s.running) {
                            nm.notify(PROGRESS_ID, progressNotification(s))
                        } else {
                            ServiceCompat.stopForeground(this@DownloadService, ServiceCompat.STOP_FOREGROUND_REMOVE)
                            if (s.phase == Phase.DONE || s.phase == Phase.ERROR) nm.notify(RESULT_ID, resultNotification(s))
                            stopSelf()
                        }
                    }
            }
        }
        return START_NOT_STICKY
    }

    private fun openApp() = PendingIntent.getActivity(
        this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun progressNotification(s: DownloadState) = NotificationCompat.Builder(this, CHANNEL)
        .setSmallIcon(R.drawable.ic_download)
        .setContentTitle(s.title.ifBlank { "Downloading" })
        .setContentText(if (s.phase == Phase.PROCESSING) "Finishing HD file..." else "${s.percent.toInt()}%")
        .setProgress(100, s.percent.toInt(), s.phase == Phase.PROCESSING || s.percent <= 0f)
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setContentIntent(openApp())
        .build()

    private fun resultNotification(s: DownloadState): android.app.Notification {
        val b = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_download)
            .setContentTitle(if (s.phase == Phase.DONE) "Download complete" else "Download failed")
            .setContentText(if (s.phase == Phase.DONE) "${s.title} - saved to ${s.saved?.location}" else s.error)
            .setAutoCancel(true)
            .setContentIntent(openApp())
        s.saved?.let { saved ->
            val view = Intent(Intent.ACTION_VIEW).setDataAndType(saved.uri, saved.mime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            b.setContentIntent(PendingIntent.getActivity(this, 1, view, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        }
        return b.build()
    }

    companion object {
        private const val CHANNEL = "downloads"
        private const val PROGRESS_ID = 1
        private const val RESULT_ID = 2
    }
}

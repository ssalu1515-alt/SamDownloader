package com.samdownloader.app

import android.app.Application
import coil.ImageLoader
import coil.ImageLoaderFactory
import coil.decode.VideoFrameDecoder

class App : Application(), ImageLoaderFactory {
    override fun onCreate() {
        super.onCreate()
        Engine.init(this)
        UpdateWorker.schedule(this)  // update notifications even when the app isn't open
    }

    // VideoFrameDecoder lets the status grid show thumbnails for video statuses.
    override fun newImageLoader() = ImageLoader.Builder(this)
        .components { add(VideoFrameDecoder.Factory()) }
        .crossfade(true)
        .build()
}

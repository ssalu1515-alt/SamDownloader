import groovy.json.JsonSlurper
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val keystoreProps = Properties().apply {
    val f = rootProject.file("keystore.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

// Telegram API key from my.telegram.org (../telegram_api.json, never committed). Without it
// the app asks for one when signing in to Telegram.
val telegramKey = rootProject.file("../telegram_api.json").takeIf { it.exists() }
    ?.let { JsonSlurper().parse(it) as Map<*, *> }.orEmpty()

android {
    namespace = "com.samdownloader.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.samdownloader.app"
        minSdk = 24
        targetSdk = 35
        versionCode = 10
        versionName = "1.2.8"
        buildConfigField("String", "TG_API_ID", "\"${telegramKey["api_id"] ?: ""}\"")
        buildConfigField("String", "TG_API_HASH", "\"${telegramKey["api_hash"] ?: ""}\"")
    }

    signingConfigs {
        create("release") {
            if (keystoreProps.isNotEmpty()) {
                storeFile = rootProject.file(keystoreProps.getProperty("storeFile"))
                storePassword = keystoreProps.getProperty("storePassword")
                keyAlias = keystoreProps.getProperty("keyAlias")
                keyPassword = keystoreProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            // yt-dlp's Python runtime is loaded reflectively; keep code unshrunk.
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName(if (keystoreProps.isNotEmpty()) "release" else "debug")
        }
    }

    // One APK per CPU type keeps downloads small; the universal APK runs on anything.
    splits {
        abi {
            isEnable = true
            reset()
            include("arm64-v8a", "armeabi-v7a", "x86_64")
            isUniversalApk = true
        }
    }

    packaging {
        jniLibs { useLegacyPackaging = true }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true; buildConfig = true }
    sourceSets["main"].assets.srcDir(layout.buildDirectory.dir("generated/telegram"))
}

// telegram.zip: the Telegram engine (../telegram_dl.py + Telethon) for the bundled Python.
// Needs Python 3.12 on the build machine (-PpythonExe=... to pick one).
val bundleTelegram by tasks.registering(Exec::class) {
    val script = rootProject.file("../tools/bundle_telegram.py")
    val out = layout.buildDirectory.file("generated/telegram/telegram.zip")
    inputs.files(script, rootProject.file("../telegram_dl.py"), rootProject.file("../telegram_cli.py"))
    outputs.file(out)
    val python = (findProperty("pythonExe") as String?)
        ?: if (System.getProperty("os.name").startsWith("Windows")) "py" else "python3.12"
    commandLine(listOf(python) + (if (python == "py") listOf("-3.12") else emptyList()) +
        listOf(script.absolutePath, out.get().asFile.absolutePath))
}
tasks.named("preBuild") { dependsOn(bundleTelegram) }
tasks.matching { it.name.endsWith("Assets") || it.name.startsWith("lint") }.configureEach {
    if (name != "bundleTelegram") dependsOn(bundleTelegram)
}

dependencies {
    val ytdl = "0.18.1"
    implementation("io.github.junkfood02.youtubedl-android:library:$ytdl")
    implementation("io.github.junkfood02.youtubedl-android:ffmpeg:$ytdl")

    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-service:2.8.7")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.documentfile:documentfile:1.0.1")
    implementation("androidx.work:work-runtime-ktx:2.10.0") // background update checks (UpdateWorker)
    implementation("io.coil-kt:coil-compose:2.7.0")
    implementation("io.coil-kt:coil-video:2.7.0")
    implementation("com.google.zxing:core:3.5.3") // QR code for Telegram's "Link Desktop Device" sign-in
}

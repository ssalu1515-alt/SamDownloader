package com.samdownloader.app

import android.content.Context
import android.webkit.CookieManager
import java.io.File

/**
 * Lets people log in to sites inside the app (WebView) so yt-dlp can download
 * private / login-only posts. Cookies are exported to a Netscape cookies.txt
 * that stays in the app's private storage.
 */
object Cookies {
    data class Site(val name: String, val loginUrl: String, val domain: String, val sessionCookie: String?)

    val sites = listOf(
        Site("Instagram", "https://www.instagram.com/accounts/login/", "instagram.com", "sessionid"),
        Site("Facebook", "https://m.facebook.com/login/", "facebook.com", "c_user"),
        Site("TikTok", "https://www.tiktok.com/login", "tiktok.com", "sessionid"),
        Site("X / Twitter", "https://x.com/i/flow/login", "x.com", "auth_token"),
        Site("Snapchat", "https://accounts.snapchat.com/accounts/v2/login", "snapchat.com", null),
        Site("LinkedIn", "https://www.linkedin.com/login", "linkedin.com", "li_at"),
    )

    private fun cookiePairs(domain: String): List<Pair<String, String>> {
        val raw = CookieManager.getInstance().getCookie("https://www.$domain") ?: return emptyList()
        return raw.split(";").mapNotNull {
            val i = it.indexOf('=')
            if (i <= 0) null else it.substring(0, i).trim() to it.substring(i + 1).trim()
        }
    }

    fun isLoggedIn(site: Site): Boolean {
        val pairs = cookiePairs(site.domain)
        return if (site.sessionCookie == null) pairs.isNotEmpty()
        else pairs.any { it.first == site.sessionCookie && it.second.isNotEmpty() }
    }

    fun logout(site: Site) {
        val cm = CookieManager.getInstance()
        for ((name, _) in cookiePairs(site.domain)) {
            for (host in listOf("https://www.${site.domain}", "https://${site.domain}")) {
                cm.setCookie(host, "$name=; Max-Age=0; Path=/; Domain=.${site.domain}")
                cm.setCookie(host, "$name=; Max-Age=0; Path=/")
            }
        }
        cm.flush()
    }

    /** Writes cookies for logged-in sites; returns null when there are none. */
    fun export(ctx: Context): File? {
        val expiry = System.currentTimeMillis() / 1000 + 365L * 24 * 3600
        val lines = sites.flatMap { site ->
            cookiePairs(site.domain).map { (k, v) -> ".${site.domain}\tTRUE\t/\tTRUE\t$expiry\t$k\t$v" }
        }
        val file = File(ctx.filesDir, "cookies.txt")
        if (lines.isEmpty()) {
            file.delete()
            return null
        }
        file.writeText("# Netscape HTTP Cookie File\n" + lines.joinToString("\n") + "\n")
        return file
    }
}

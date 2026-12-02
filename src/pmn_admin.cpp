#include "pmn_admin.h"

#include "weather_service.h"

#include <Preferences.h>
#include <WiFi.h>
#include <esp_random.h>
#include <mbedtls/pkcs5.h>

#include <cstring>

#include "pc_stats.h"
#include "telemetry_slots.h"

namespace pc_stats {
namespace {

constexpr char kUser[] = "root";
constexpr char kInitialPassword[] = "root";
constexpr char kSessionCookie[] = "pmn_session=";
constexpr uint32_t kSessionTimeoutMs = 30 * 60 * 1000;
constexpr unsigned kPasswordIterations = 12'000;

struct PasswordRecord {
    uint8_t salt[16];
    uint8_t hash[32];
};

WebServer *web;
const AdminContext *admin;
PasswordRecord passwordRecord{};
bool hasPasswordRecord = false;
bool passwordRecordReadable = true;
bool scanRequested = false;
char loginToken[33] = {};
char sessionToken[33] = {};
char actionToken[33] = {};
uint32_t lastSessionUse = 0;

extern const char portalFontStart[] asm("_binary_unbounded_portal_woff2_start");
extern const char portalFontEnd[] asm("_binary_unbounded_portal_woff2_end");

constexpr char kPageStart[] PROGMEM = R"HTML(<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>PMN-Manager Administration</title>
<style>
@font-face{font-family:Unbounded;src:url('/fonts/unbounded.woff2') format('woff2');font-style:normal;font-weight:300 700;font-display:swap}
:root{color-scheme:dark;--bg:#060a18;--card:#0d1530;--ink:#edeff3;--muted:#9aa3b8;--line:#364060;--red:#e5112e;--cyan:#22e5ea;--warn:#ff7587;font:400 14px/1.65 Unbounded,system-ui,sans-serif;background:var(--bg);color:var(--ink)}
*{box-sizing:border-box}main{max-width:49rem;margin:auto;padding:2rem 1rem 3rem}.head{border-bottom:2px solid;border-image:linear-gradient(90deg,var(--red),var(--cyan)) 1;padding-bottom:.85rem}
h1{font-size:clamp(1.4rem,5.5vw,2.25rem);font-weight:600;line-height:1.15;margin:0}h2{font-size:1.25rem;font-weight:600;margin:0 0 .65rem}h3{font-size:1rem;font-weight:550;margin:0}p{margin:.45rem 0;color:var(--muted)}
a{color:var(--cyan)}nav,.host{display:flex;flex-wrap:wrap;gap:.45rem;align-items:center}nav{padding:.75rem 0}nav a,nav button{display:inline-block;padding:.45rem .7rem}nav form,.host form{margin-left:auto}
section,.notice{margin:1rem 0;padding:1rem;background:var(--card);border:1px solid var(--line);border-radius:.5rem}.notice{border-left:3px solid var(--cyan)}.warn{color:var(--warn);border-left-color:var(--warn)}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,9rem),1fr));gap:.75rem;margin:.75rem 0}dt{font-size:.875rem;color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}.host{padding:.65rem 0;border-top:1px solid var(--line);overflow-wrap:anywhere}.host p{margin:0}.online{color:var(--cyan)}.offline{color:var(--warn)}code{font:inherit;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
label{display:block;margin:.75rem 0}input,select,button{font:inherit;border:1px solid var(--line);border-radius:.35rem;padding:.5rem .65rem;background:var(--bg);color:var(--ink)}input,select{display:block;width:100%;margin-top:.25rem}button{color:var(--cyan);cursor:pointer}button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}.login{max-width:26rem;margin:2rem auto}
</style></head><body><main><header class="head"><h1>PMN-Manager</h1></header>)HTML";

void randomToken(char (&token)[33])
{
    const char digits[] = "0123456789abcdef";
    uint8_t bytes[16];
    esp_fill_random(bytes, sizeof(bytes));
    for (size_t i = 0; i < sizeof(bytes); ++i) {
        token[i * 2] = digits[bytes[i] >> 4];
        token[i * 2 + 1] = digits[bytes[i] & 15];
    }
    token[32] = '\0';
}

bool derivePassword(const String &password, const uint8_t (&salt)[16], uint8_t (&hash)[32])
{
    return mbedtls_pkcs5_pbkdf2_hmac_ext(MBEDTLS_MD_SHA256,
        reinterpret_cast<const unsigned char *>(password.c_str()), password.length(),
        salt, sizeof(salt), kPasswordIterations, sizeof(hash), hash) == 0;
}

bool validPassword(const String &password)
{
    if (!passwordRecordReadable || password.isEmpty() || password.length() > 64) return false;
    if (!hasPasswordRecord) return password == kInitialPassword;
    uint8_t hash[32];
    if (!derivePassword(password, passwordRecord.salt, hash)) return false;
    uint8_t difference = 0;
    for (size_t i = 0; i < sizeof(hash); ++i) difference |= hash[i] ^ passwordRecord.hash[i];
    return difference == 0;
}

void addEscaped(String &page, const char *text)
{
    while (text && *text) {
        switch (*text) {
        case '&': page += "&amp;"; break;
        case '<': page += "&lt;"; break;
        case '>': page += "&gt;"; break;
        case '"': page += "&quot;"; break;
        case '\'': page += "&#39;"; break;
        default: page += *text; break;
        }
        ++text;
    }
}

void addToken(String &page, const char *token = actionToken)
{
    page += "<input type='hidden' name='token' value='";
    page += token;
    page += "'>";
}

String pageStart(bool signedIn)
{
    String page;
    page.reserve(6144);
    page += FPSTR(kPageStart);
    if (signedIn) {
        page += "<nav aria-label='Administration'><a href='/'>Overview</a><a href='/pcs'>PCs</a><a href='/network'>Wi-Fi</a><a href='/weather'>Weather</a>"
                "<a href='/account'>Account</a><form method='post' action='/logout'>";
        addToken(page);
        page += "<button>Sign out</button></form></nav>";
    }
    return page;
}

void preventCaching()
{
    web->sendHeader("Cache-Control", "no-store");
    web->sendHeader("X-Content-Type-Options", "nosniff");
    web->sendHeader("X-Frame-Options", "DENY");
}

void pageEnd(String &page, int status = 200)
{
    page += "</main></body></html>";
    preventCaching();
    web->send(status, "text/html; charset=utf-8", page);
}

void redirect(const char *location)
{
    preventCaching();
    web->sendHeader("Location", location);
    web->send(303, "text/plain", "");
}

void notice(const char *title, const char *body, const char *back, int status = 200)
{
    String page = pageStart(true);
    page += "<section><h2>";
    page += title;
    page += "</h2><p>";
    page += body;
    page += "</p><a href='";
    page += back;
    page += "'>Back to administration</a></section>";
    pageEnd(page, status);
}

bool signedIn()
{
    if (!sessionToken[0] || millis() - lastSessionUse >= kSessionTimeoutMs) return false;
    const String cookies = web->header("Cookie");
    for (unsigned start = 0; start < cookies.length();) {
        const int delimiter = cookies.indexOf(';', start);
        const unsigned end = delimiter < 0 ? cookies.length() : static_cast<unsigned>(delimiter);
        String cookie = cookies.substring(start, end);
        cookie.trim();
        if (cookie.startsWith(kSessionCookie) && cookie.substring(sizeof(kSessionCookie) - 1) == sessionToken) {
            lastSessionUse = millis();
            return true;
        }
        start = end + 1;
    }
    return false;
}

bool requireAdmin(bool form = false)
{
    if (!signedIn()) {
        redirect("/login");
        return false;
    }
    if (form && web->arg("token") != actionToken) {
        notice("Session check failed", "Reload the page and submit the form again.", "/", 403);
        return false;
    }
    return true;
}

void setSessionCookie(const char *token)
{
    String cookie = kSessionCookie;
    cookie += token;
    cookie += "; Path=/; HttpOnly; SameSite=Strict";
    if (!*token) cookie += "; Max-Age=0";
    web->sendHeader("Set-Cookie", cookie);
}

void showLogin(const char *error = nullptr, int status = 200)
{
    if (!loginToken[0]) randomToken(loginToken);
    String page = pageStart(false);
    page += "<section class='login'><h2>Administration sign-in</h2>";
    if (error) {
        page += status == 200 ? "<p class='notice' role='status'>" : "<p class='notice warn' role='alert'>";
        page += error;
        page += "</p>";
    }
    page += "<form method='post' action='/login'>";
    addToken(page, loginToken);
    page += "<label>Username<input name='username' maxlength='16' autocomplete='username' required></label>"
            "<label>Password<input name='password' type='password' maxlength='64' autocomplete='current-password' required></label>"
            "<button>Sign in</button></form></section>";
    pageEnd(page, status);
}

void signIn()
{
    if (!loginToken[0] || web->arg("token") != loginToken) {
        showLogin("Reload the sign-in page and try again.", 403);
        return;
    }
    if (web->arg("username") != kUser || !validPassword(web->arg("password"))) {
        showLogin("Incorrect username or password.", 401);
        return;
    }
    randomToken(sessionToken);
    randomToken(actionToken);
    lastSessionUse = millis();
    setSessionCookie(sessionToken);
    redirect("/");
}

void signOut(const char *destination)
{
    sessionToken[0] = '\0';
    actionToken[0] = '\0';
    setSessionCookie("");
    redirect(destination);
}

void addWifiResult(String &page)
{
    switch (admin->wifiChange) {
    case WifiChange::Applied:
        page += "<p class='notice' role='status'>The new Wi-Fi network is connected and saved.</p>";
        break;
    case WifiChange::Rejected:
        page += "<p class='notice warn' role='alert'>Could not join the new network. The previous Wi-Fi settings were kept.</p>";
        break;
    case WifiChange::StorageError:
        page += "<p class='notice warn' role='alert'>Could not save the new network. The previous Wi-Fi settings were kept.</p>";
        break;
    case WifiChange::None:
        break;
    }
}

const char *hostStatus(const AdminHost &host)
{
    if (host.online) return "Online";
    return host.seen ? "Offline" : "Waiting for first packet";
}

void showOverview()
{
    if (!requireAdmin()) return;
    String page = pageStart(true);
    addWifiResult(page);
    page += "<section><h2>Display status</h2><dl><div><dt>Mode</dt><dd>";
    page += admin->setup ? "Wi-Fi setup access point" : "Connected to LAN";
    page += "</dd></div><div><dt>Network</dt><dd>";
    addEscaped(page, (admin->setup ? WiFi.softAPSSID() : WiFi.SSID()).c_str());
    page += "</dd></div><div><dt>IP address</dt><dd>";
    page += (admin->setup ? WiFi.softAPIP() : WiFi.localIP()).toString();
    page += "</dd></div><div><dt>Device name</dt><dd>";
    addEscaped(page, admin->deviceName.c_str());
    page += "</dd></div><div><dt>Uptime</dt><dd>";
    page += millis() / 1000;
    page += " s</dd></div></dl></section><section><h2>PC on display</h2><p>PC ";
    page += admin->selected;
    const AdminHost selected = admin->host(admin->selected);
    if (selected.seen) {
        page += " &middot; ";
        addEscaped(page, selected.name);
    }
    page += " &middot; ";
    page += hostStatus(selected);
    page += "</p><a href='/pcs'>Manage PCs</a></section><section><h2>Maintenance</h2><details>"
            "<summary>Restart the display</summary><form method='post' action='/restart'>";
    addToken(page);
    page += "<button>Restart now</button></form></details></section>";
    pageEnd(page);
}

void showPcs()
{
    if (!requireAdmin()) return;
    String page = pageStart(true);
    page += "<section><h2>PCs</h2>";
    if (admin->setup) {
        page += "<p><a href='/network'>Connect the display to Wi-Fi</a> to receive telemetry.</p>";
    } else {
        page += "<p>Start the agent on each PC with a unique ID and send telemetry to <strong>";
        page += WiFi.localIP().toString();
        page += ':';
        page += kTelemetryPort;
        page += "</strong> (UDP).</p>";
    }
    for (unsigned id = 0; id < kHostCount; ++id) {
        const AdminHost host = admin->host(id);
        const bool selected = id == admin->selected;
        if (!host.online && !selected && id != 0) continue;
        const bool showSource = host.seen && (host.online || selected);
        page += "<article class='host'><div><h3>PC ";
        page += id;
        if (showSource) {
            page += " &middot; ";
            addEscaped(page, host.name);
        }
        page += host.online ? "</h3><p class='online'>" : "</h3><p class='offline'>";
        page += hostStatus(host);
        if (selected) {
            page += " &middot; On display";
        }
        if (id == 0) page += " &middot; Default PC";
        else if (isAutomaticId(id)) page += " &middot; Automatic or fixed";
        else page += " &middot; Fixed only";
        page += "</p>";
        if (showSource) {
            page += "<p>Source IP: ";
            page += host.address.toString();
            page += " &middot; Last packet: ";
            page += host.lastSeenSeconds;
            page += host.reserved ? " s ago &middot; Authenticated reservation</p>" : " s ago</p>";
            if (static_cast<uint32_t>(host.conflict)) {
                page += "<p class='warn'>PC ID conflict. A packet was refused from ";
                page += host.conflict.toString();
                page += ".</p>";
            }
        }
        page += "</div>";
        if (!selected) {
            page += "<form action='/select' method='post'>";
            addToken(page);
            page += "<button name='id' value='";
            page += id;
            page += "'>Show on display</button></form>";
        }
        page += "</article>";
    }
    page += "<a href='/pcs'>Refresh list</a></section>";
    page += "<section><h2>Automatic PC IDs</h2><p>Paired agents use PC1 through PC7. PC0 and PC8 through PC15 use fixed IDs.</p>";
    const char *key = admin->telemetryKey();
    if (*key) {
        page += "<p>Copy this key into each paired agent's configuration.</p><details><summary>Show telemetry key</summary><code>";
        page += key;
        page += "</code></details><p>After replacing the key, update each paired agent.</p>";
    }
    page += "<form action='/pcs/telemetry-key' method='post'>";
    addToken(page);
    page += *key ? "<button>Replace telemetry key</button></form>" : "<button>Generate telemetry key</button></form>";
    page += "</section>";
    pageEnd(page);
}

void selectHost()
{
    if (!requireAdmin(true)) return;
    const String input = web->arg("id");
    const unsigned id = input.toInt();
    if (id >= kHostCount || input != String(id) || (id && id != admin->selected && !admin->host(id).online)) {
        notice("Unknown PC", "Refresh the list and choose a telemetry source.", "/pcs", 400);
    } else if (!admin->selectHost(id)) {
        notice("Could not save your selection", "Try again.", "/pcs", 500);
    } else {
        redirect("/pcs");
    }
}

void showWifi()
{
    if (!requireAdmin()) return;
    String page = pageStart(true);
    page += "<section><h2>Wi-Fi</h2>";
    addWifiResult(page);
    if (!admin->setup) {
        page += "<p>Connected to <strong>";
        addEscaped(page, WiFi.SSID().c_str());
        page += "</strong> &middot; ";
        page += WiFi.RSSI();
        page += " dBm</p>";
    }
    const int count = WiFi.scanComplete();
    if (count == WIFI_SCAN_RUNNING) {
        page += "<p role='status'>Scanning for nearby 2.4 GHz networks&hellip; <a href='/network'>Refresh</a></p>"
                "<script>setTimeout(()=>location.reload(),1500)</script></section>";
        pageEnd(page);
        return;
    }
    if (scanRequested && count < 0) {
        page += "<p class='notice warn'>The scan did not finish. Try again or enter the network name manually.</p>";
    }
    page += "<form method='post' action='/network/scan'>";
    addToken(page);
    page += "<button>Scan for Wi-Fi networks</button></form></section><section><h2>Join a network</h2>"
            "<form method='post' action='/network/join'>";
    addToken(page);
    if (count > 0) {
        page += "<label>Nearby networks<select name='network'><option value=''>Select a network</option>";
        for (int i = 0, shown = 0; i < count && shown < 20; ++i) {
            const String ssid = WiFi.SSID(i);
            if (ssid.isEmpty()) continue;
            bool duplicate = false;
            for (int j = 0; j < i && !duplicate; ++j) duplicate = ssid == WiFi.SSID(j);
            if (duplicate) continue;
            page += "<option value='";
            addEscaped(page, ssid.c_str());
            page += "'>";
            addEscaped(page, ssid.c_str());
            page += " &middot; ";
            page += WiFi.RSSI(i);
            page += WiFi.encryptionType(i) == WIFI_AUTH_OPEN ? " dBm &middot; Open</option>" : " dBm &middot; Secured</option>";
            ++shown;
        }
        page += "</select></label>";
    } else if (count == 0) {
        page += "<p>No networks found. Enter the network name manually or start another scan.</p>";
    }
    page += "<label>Network name (manual or hidden)<input name='ssid' maxlength='32' autocomplete='off'></label>";
    if (count > 0) page += "<p>A manual name takes precedence over the selection above.</p>";
    page += "<label>Wi-Fi password<input name='password' type='password' maxlength='64' autocomplete='new-password'></label>"
            "<p>Leave the password empty for an open network. The display restarts to test the connection.</p>"
            "<button>Connect and restart</button></form></section>";
    pageEnd(page);
}

void startScan()
{
    if (!requireAdmin(true)) return;
    scanRequested = true;
    if (WiFi.scanComplete() != WIFI_SCAN_RUNNING) WiFi.scanNetworks(true);
    redirect("/network");
}

void joinWifi()
{
    if (!requireAdmin(true)) return;
    String ssid = web->arg("ssid");
    if (ssid.isEmpty()) ssid = web->arg("network");
    const String password = web->arg("password");
    if (ssid.isEmpty() || ssid.length() > 32 || password.length() > 64 ||
        (!password.isEmpty() && password.length() < 8) || std::strlen(ssid.c_str()) != ssid.length() ||
        std::strlen(password.c_str()) != password.length()) {
        notice("Invalid Wi-Fi settings", "Enter a network name and a valid Wi-Fi password.", "/network", 400);
        return;
    }
    WifiProfile profile;
    strlcpy(profile.ssid, ssid.c_str(), sizeof(profile.ssid));
    strlcpy(profile.password, password.c_str(), sizeof(profile.password));
    Preferences prefs;
    if (!prefs.begin("pc_stats", false) || prefs.putBytes("wifi_next", &profile, sizeof(profile)) != sizeof(profile)) {
        notice("Could not save the Wi-Fi request", "The previous network settings were kept.", "/network", 500);
        return;
    }
    notice("Testing the new network", "PMN-Manager is restarting. Use the IP address shown on the display once it reconnects.", "/network");
    admin->requestRestart();
}

void showAccount()
{
    if (!requireAdmin()) return;
    String page = pageStart(true);
    page += "<section><h2>Administrator account</h2><p>Signed in as <strong>root</strong>.</p>";
    if (!hasPasswordRecord) page += "<p class='notice warn'>This account uses its initial password.</p>";
    page += "<form method='post' action='/account/password'>";
    addToken(page);
    page += "<label>Current password<input name='current' type='password' maxlength='64' autocomplete='current-password' required></label>"
            "<label>New password<input name='password' type='password' minlength='8' maxlength='64' autocomplete='new-password' required></label>"
            "<label>Confirm new password<input name='confirm' type='password' minlength='8' maxlength='64' autocomplete='new-password' required></label>"
            "<p>The new password must be at least 8 characters. You will be signed out when it changes.</p>"
            "<button>Change password</button></form></section>";
    pageEnd(page);
}

void addPlace(String &page, const WeatherPlace &place)
{
    addEscaped(page, place.name);
    if (place.region[0] && std::strcmp(place.name, place.region) != 0) {
        page += ", ";
        addEscaped(page, place.region);
    }
    if (place.country[0] && std::strcmp(place.region, place.country) != 0) {
        page += ", ";
        addEscaped(page, place.country);
    }
}

void showWeather()
{
    if (!requireAdmin()) return;
    auto &weather = admin->weather;
    const auto &view = weather.view();
    String page = pageStart(true);
    page += "<section><h2>Weather</h2>";
    if (view.place.name[0]) {
        page += "<p><strong>";
        addPlace(page, view.place);
        page += "</strong></p>";
        switch (view.state) {
        case WeatherState::Waiting: page += "<p>Waiting for the first update.</p>"; break;
        case WeatherState::Stale: page += "<p>Showing the last available conditions.</p>"; break;
        case WeatherState::Unavailable: page += "<p>Weather is currently unavailable.</p>"; break;
        case WeatherState::Ready: page += "<p>Updates every 30 minutes.</p>"; break;
        default: break;
        }
        page += "<form action='/weather/clear' method='post'>";
        addToken(page);
        page += "<button>Remove city</button></form>";
    }
    if (admin->setup) {
        page += "<p><a href='/network'>Connect to Wi-Fi</a> to search for a city.</p>";
    } else {
        page += "<form action='/weather/search' method='post'>";
        addToken(page);
        page += "<label>City or postal code<input type=\"search\" name=\"city\" minlength=\"2\" maxlength=\"72\" required value=\"";
        addEscaped(page, weather.query());
        page += "\"></label><button>Search</button></form>";
        if (weather.searchState() == WeatherService::SearchState::Working) {
            page += "<p role='status'>Searching for cities…</p><script>setTimeout(()=>location.replace('/weather'),1200)</script>";
        } else if (weather.searchState() == WeatherService::SearchState::Failed) {
            page += "<p>City search is unavailable. Check the display's internet connection and try again.</p>";
        } else if (weather.searchState() == WeatherService::SearchState::Done && !weather.placeCount()) {
            page += "<p>No cities found.</p>";
        }
        for (unsigned index = 0; index < weather.placeCount(); ++index) {
            page += "<article class='host'><p>";
            addPlace(page, weather.place(index));
            page += "</p><form action='/weather/select' method='post'>";
            addToken(page);
            page += "<input type='hidden' name='search' value='";
            page += weather.searchId();
            page += "'><button name='place' value='";
            page += index;
            page += "'>Use this city</button></form></article>";
        }
    }
    page += "<p><a href='https://open-meteo.com/'>Open-Meteo</a> · Météo-France AROME and ARPEGE · "
            "<a href='https://open-meteo.com/en/licence'>Data licence</a></p></section>";
    pageEnd(page);
}

void changePassword()
{
    if (!requireAdmin(true)) return;
    if (!validPassword(web->arg("current"))) {
        notice("Incorrect current password", "The administrator password was kept.", "/account", 403);
        return;
    }
    const String password = web->arg("password");
    if (password.length() < 8 || password.length() > 64 || password != web->arg("confirm")) {
        notice("Check the new password", "Enter 8 to 64 characters and use the same password in both fields.", "/account", 400);
        return;
    }
    PasswordRecord next{};
    esp_fill_random(next.salt, sizeof(next.salt));
    Preferences prefs;
    if (!derivePassword(password, next.salt, next.hash) || !prefs.begin("pc_stats", false) ||
        prefs.putBytes("admin_hash", &next, sizeof(next)) != sizeof(next)) {
        notice("Could not change the password", "The administrator password was kept.", "/account", 500);
        return;
    }
    passwordRecord = next;
    hasPasswordRecord = true;
    signOut("/login?changed=1");
}

} // namespace

void configureAdmin(WebServer &server, const AdminContext &context)
{
    web = &server;
    admin = &context;
    Preferences prefs;
    if (prefs.begin("pc_stats", true) && prefs.isKey("admin_hash")) {
        hasPasswordRecord = true;
        passwordRecordReadable = prefs.getBytesLength("admin_hash") == sizeof(passwordRecord) &&
                                 prefs.getBytes("admin_hash", &passwordRecord, sizeof(passwordRecord)) == sizeof(passwordRecord);
    }
    const char *headers[] = {"Cookie"};
    web->collectHeaders(headers, 1);
    web->on("/fonts/unbounded.woff2", HTTP_GET, [] {
        web->sendHeader("Cache-Control", "public, max-age=86400");
        web->sendHeader("X-Content-Type-Options", "nosniff");
        web->send_P(200, "font/woff2", portalFontStart, portalFontEnd - portalFontStart);
    });
    web->on("/", HTTP_GET, showOverview);
    web->on("/login", HTTP_GET, [] {
        if (signedIn()) redirect("/");
        else if (web->hasArg("changed")) showLogin("Password changed. Sign in with your new password.");
        else showLogin();
    });
    web->on("/login", HTTP_POST, signIn);
    web->on("/logout", HTTP_POST, [] { if (requireAdmin(true)) signOut("/login"); });
    web->on("/pcs", HTTP_GET, showPcs);
    web->on("/pcs/telemetry-key", HTTP_POST, [] {
        if (!requireAdmin(true)) return;
        if (!admin->rotateTelemetryKey()) {
            notice("Could not save the telemetry key", "Try again.", "/pcs", 500);
        } else {
            redirect("/pcs");
        }
    });
    web->on("/select", HTTP_POST, selectHost);
    web->on("/network", HTTP_GET, showWifi);
    web->on("/network/scan", HTTP_POST, startScan);
    web->on("/network/join", HTTP_POST, joinWifi);
    web->on("/weather", HTTP_GET, showWeather);
    web->on("/weather/search", HTTP_POST, [] {
        if (!requireAdmin(true)) return;
        String query = web->arg("city");
        query.trim();
        if (admin->weather.search(query.c_str())) redirect("/weather");
        else notice("City search unavailable", "Enter a city or postal code and check the display's Wi-Fi connection.", "/weather", 400);
    });
    web->on("/weather/select", HTTP_POST, [] {
        if (!requireAdmin(true)) return;
        const String index = web->arg("place");
        const String search = web->arg("search");
        const unsigned place = index.toInt();
        const uint32_t searchId = search.toInt();
        if (index == String(place) && search == String(searchId) && admin->weather.select(place, searchId)) redirect("/weather");
        else notice("Could not save this city", "Search again and select a city from the results.", "/weather", 400);
    });
    web->on("/weather/clear", HTTP_POST, [] {
        if (!requireAdmin(true)) return;
        if (admin->weather.clear()) redirect("/weather");
        else notice("Could not remove the city", "Try again.", "/weather", 500);
    });
    web->on("/account", HTTP_GET, showAccount);
    web->on("/account/password", HTTP_POST, changePassword);
    web->on("/restart", HTTP_POST, [] {
        if (!requireAdmin(true)) return;
        notice("Restarting the display", "Wait a moment, then open PMN-Manager again.", "/");
        admin->requestRestart();
    });
    web->onNotFound([] {
        if (admin->setup && web->method() == HTTP_GET) {
            redirect((String("http://") + WiFi.softAPIP().toString() + "/").c_str());
        } else {
            web->send(404, "text/plain", "Page not found.");
        }
    });
}

} // namespace pc_stats

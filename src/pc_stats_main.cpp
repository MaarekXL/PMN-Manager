#include "pc_stats.h"

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DNSServer.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <esp_timer.h>
#include <sdkconfig.h>

#include <cmath>
#include <cstdlib>
#include <cstring>

#include "display_hardware.h"
#include "esp_lv_adapter_arduino.h"
#include "pmn_admin.h"
#include "telemetry_auth.h"
#include "telemetry_slots.h"
#include "weather_service.h"

namespace {
using namespace pc_stats;

constexpr char kApPassword[] = "pmnmanager";
constexpr size_t kPacketSize = 1024;
constexpr size_t kWireSize = kPacketSize + 128;
constexpr uint64_t kChallengeLifetimeUs = 3'000'000;
constexpr uint32_t kWifiRetryMs = 10'000;
constexpr uint32_t kWifiSetupAfterMs = 90'000;
constexpr uint32_t kDashboardRefreshMs = 1'000;
constexpr uint32_t kAutomaticSaveDelayMs = 2'000;
constexpr uint32_t kAutomaticSaveIntervalMs = 30'000;
constexpr char kAutomaticOwnersKey[] = "auto_slots_v1";
// At 14 MHz, each 820-clock line takes 58.6 us, giving DMA more time to refill.
constexpr DisplayHardwareConfig kPmnDisplay{20, 14'000'000, true};
static_assert(CONFIG_ESP32S3_DATA_CACHE_LINE_SIZE == 64,
              "PMN-Manager requires the ESP-IDF SDK built with 64-byte data cache lines");

struct Host {
    Sample latest;
    uint32_t receivedAt = 0;
    bool seen = false;
    IPAddress address;
};

Host hosts[kHostCount];
TelemetrySlots slots;
TelemetryAuth telemetryAuth;
WeatherService weather;
WiFiUDP udp;
DNSServer dns;
WebServer web(80);
unsigned selected = 0;
bool portal = false;
bool stationConnected = false;
bool udpReady = false;
bool renderedOnline = false;
bool needsRender = true;
bool samplePending = false;
bool weatherNeedsRender = false;
uint32_t renderedAt = 0;
uint32_t disconnectedAt = 0;
uint32_t lastRetryAt = 0;
uint32_t restartAt = 0;
WifiChange wifiChange = WifiChange::None;
String deviceName;
IPAddress displayAddress;

void copyText(JsonVariantConst value, char *out, size_t capacity)
{
    const char *text = value.as<const char *>();
    size_t index = 0;
    while (text && *text && index < capacity - 1) {
        const unsigned char ch = *text++;
        out[index++] = ch >= 32 && ch <= 126 ? ch : '?';
    }
    out[index] = '\0';
}

float readNumber(JsonVariantConst value, float minimum, float maximum, float missing = -1)
{
    if (!value.is<float>()) return missing;
    const float number = value.as<float>();
    return std::isfinite(number) && number >= minimum && number <= maximum ? number : missing;
}

bool decodePacket(const char *packet, size_t size, unsigned &id, Sample &sample, bool managed = false)
{
    JsonDocument document;
    if (deserializeJson(document, packet, size, DeserializationOption::NestingLimit(4)) ||
        !document["v"].is<unsigned>() || document["v"].as<unsigned>() != 1 ||
        !document["id"].is<unsigned>()) {
        return false;
    }
    id = document["id"].as<unsigned>();
    if (id >= kHostCount && !(managed && id == kAutoPcId)) return false;
    copyText(document["name"], sample.name, sizeof(sample.name));
    if (!sample.name[0]) return false;
    copyText(document["system"], sample.system, sizeof(sample.system));
    copyText(document["clock"], sample.clock, sizeof(sample.clock));
    const JsonVariantConst cpu = document["cpu"];
    const JsonVariantConst gpu = document["gpu"];
    const JsonVariantConst ram = document["ram"];
    const JsonVariantConst vram = document["vram"];
    const JsonVariantConst disk = document["disk"];
    const JsonVariantConst network = document["net"];
    const JsonVariantConst battery = document["battery"];
    copyText(cpu["name"], sample.cpu, sizeof(sample.cpu));
    copyText(gpu["name"], sample.gpu, sizeof(sample.gpu));
    sample.cpuLoad = readNumber(cpu["load"], 0, 100);
    sample.cpuTemp = readNumber(cpu["temp"], -99, 150, -999);
    sample.cpuMhz = readNumber(cpu["mhz"], 0, 20'000);
    sample.cpuWatts = readNumber(cpu["watts"], 0, 10'000);
    sample.gpuLoad = readNumber(gpu["load"], 0, 100);
    sample.gpuTemp = readNumber(gpu["temp"], -99, 150, -999);
    sample.gpuMhz = readNumber(gpu["mhz"], 0, 20'000);
    sample.gpuWatts = readNumber(gpu["watts"], 0, 10'000);
    sample.gpuReclaimableMiB = readNumber(gpu["reclaimable_mib"], 0, 16'777'216);
    constexpr float maxGiB = 16'777'216;
    sample.ramUsed = readNumber(ram["used"], 0, maxGiB);
    sample.ramTotal = readNumber(ram["total"], 0, maxGiB);
    sample.vramUsed = readNumber(vram["used"], 0, maxGiB);
    sample.vramTotal = readNumber(vram["total"], 0, maxGiB);
    sample.diskUsed = readNumber(disk["used"], 0, maxGiB);
    sample.diskTotal = readNumber(disk["total"], 0, maxGiB);
    sample.download = readNumber(network["rx"], 0, 1'000'000);
    sample.upload = readNumber(network["tx"], 0, 1'000'000);
    sample.battery = readNumber(battery["pct"], 0, 100);
    sample.hasBattery = battery.is<JsonObjectConst>();
    sample.onAc = battery["ac"].is<bool>() && battery["ac"].as<bool>();
    sample.fan = readNumber(document["fan"], 0, 100'000);
    sample.uptime = document["uptime"].is<uint32_t>() ? document["uptime"].as<uint32_t>() : 0;
    return true;
}

void replyTelemetry(const IPAddress &address, uint16_t port, const String &message)
{
    const String signature = telemetryAuth.sign(message);
    if (signature.length() == 64 && udp.beginPacket(address, port)) {
        udp.print(message);
        udp.print('|');
        udp.print(signature);
        udp.endPacket();
    }
}

char *nextField(char *&packet)
{
    if (!packet) return nullptr;
    char *value = packet;
    packet = std::strchr(packet, '|');
    if (packet) *packet++ = '\0';
    return value;
}

int receiveManaged(char *packet, const IPAddress &address, uint16_t port, uint32_t now, Sample &sample)
{
    if (!telemetryAuth.key()[0]) return -1;
    const char *kind = nextField(packet);
    if (std::strcmp(kind, "Q") == 0) {
        const char *nonce = nextField(packet);
        if (TelemetryAuth::isHex(nonce, 32) && packet && telemetryAuth.verify(String("Q|") + nonce, packet)) {
            char stamp[24];
            snprintf(stamp, sizeof(stamp), "%llu", static_cast<unsigned long long>(esp_timer_get_time()));
            replyTelemetry(address, port, String("H|") + nonce + '|' + telemetryAuth.boot() + '|' + stamp + '|' + slots.occupied(now));
        }
        return -1;
    }
    if (std::strcmp(kind, "T") != 0) return -1;
    const char *stampText = nextField(packet);
    const char *client = nextField(packet);
    const char *signature = nextField(packet);
    if (!stampText || !TelemetryAuth::isHex(client, 32) || !signature || !packet) return -1;
    const size_t size = std::strlen(packet);
    const size_t stampSize = std::strlen(stampText);
    if (!stampSize || stampSize > 19 || std::strspn(stampText, "0123456789") != stampSize || size >= kPacketSize) return -1;
    const uint64_t stamp = std::strtoull(stampText, nullptr, 10);
    const uint64_t clock = esp_timer_get_time();
    if (stamp > clock || clock - stamp >= kChallengeLifetimeUs) return -1;
    const String signedText = String("T|") + telemetryAuth.boot() + '|' + stampText + '|' + client + '|' + packet;
    unsigned wanted;
    if (!telemetryAuth.verify(signedText, signature) || !decodePacket(packet, size, wanted, sample, true)) return -1;
    const SlotClaim claim = slots.managed(wanted, client, stamp, static_cast<uint32_t>(address), now);
    replyTelemetry(address, port, String("A|") + telemetryAuth.boot() + '|' + stampText + '|' + client +
                                    '|' + claim.status + '|' + claim.id + '|' + slots.occupied(now));
    return claim.id;
}

bool readTelemetry()
{
    bool newSelectedSample = false;
    slots.expire(millis());
    for (unsigned packetCount = 0; packetCount < 8; ++packetCount) {
        const int size = udp.parsePacket();
        if (size <= 0) break;
        if (size >= static_cast<int>(kWireSize)) {
            while (udp.available()) udp.read();
            continue;
        }
        char packet[kWireSize];
        if (udp.read(packet, size) != size) continue;
        if (std::memchr(packet, '\0', size)) continue;
        packet[size] = '\0';
        const IPAddress address = udp.remoteIP();
        const uint16_t port = udp.remotePort();
        const uint32_t now = millis();
        Sample sample;
        unsigned id;
        if (packet[1] == '|' && (packet[0] == 'Q' || packet[0] == 'T')) {
            const int assigned = receiveManaged(packet, address, port, now, sample);
            if (assigned < 0) continue;
            id = static_cast<unsigned>(assigned);
        } else if (size >= static_cast<int>(kPacketSize) || !decodePacket(packet, size, id, sample) ||
                   !slots.legacy(id, static_cast<uint32_t>(address), now)) {
            continue;
        }
        hosts[id] = {sample, now, true, address};
        newSelectedSample |= id == selected;
    }
    return newSelectedSample;
}

AdminHost adminHost(unsigned id)
{
    const Host &host = hosts[id];
    const uint32_t now = millis();
    return {host.latest.name, host.seen, stationConnected && slots.active(id, now), host.address,
            host.seen ? (now - host.receivedAt) / 1000 : 0, slots.reserved(id, now), IPAddress(slots.conflict(id, now))};
}

bool selectHost(unsigned id)
{
    if (selected == id) return true;
    Preferences settings;
    if (!settings.begin("pc_stats", false) || settings.putUChar("host", id) != 1) return false;
    selected = id;
    samplePending = slots.active(id, millis());
    needsRender = true;
    return true;
}

void requestRestart()
{
    restartAt = millis() + 1500;
}

void loadAutomaticOwners(Preferences &settings)
{
    AutomaticOwners owners{};
    if (!settings.isKey(kAutomaticOwnersKey) ||
        settings.getBytesLength(kAutomaticOwnersKey) != sizeof(owners) ||
        settings.getBytes(kAutomaticOwnersKey, owners.data(), sizeof(owners)) != sizeof(owners)) return;
    for (auto &owner : owners) {
        if (owner.back() || !TelemetryAuth::isHex(owner.data(), owner.size() - 1)) owner = {};
    }
    slots.restoreAutomaticOwners(owners);
}

void saveAutomaticOwners(uint32_t now, bool restarting)
{
    static bool queued = false;
    static bool attempted = false;
    static uint32_t queuedAt = 0;
    static uint32_t attemptedAt = 0;
    if (!slots.preferencesDirty()) return;
    if (!queued) {
        queued = true;
        queuedAt = now;
    }
    if (!restarting && (now - queuedAt < kAutomaticSaveDelayMs ||
                        (attempted && now - attemptedAt < kAutomaticSaveIntervalMs))) return;
    attempted = true;
    attemptedAt = now;

    Preferences settings;
    const auto &owners = slots.automaticOwners();
    if (settings.begin("pc_stats", false) &&
        settings.putBytes(kAutomaticOwnersKey, owners.data(), sizeof(owners)) == sizeof(owners)) {
        slots.preferencesSaved();
        queued = false;
    } else {
        Serial.println("PMN-Manager: could not save automatic PC IDs");
    }
}

void startSetup()
{
    portal = true;
    web.stop();
    udp.stop();
    MDNS.end();
    WiFi.persistent(false);
    WiFi.setAutoReconnect(false);
    WiFi.disconnect(true, false);
    WiFi.mode(WIFI_AP_STA);
    const String apName = String("PMN-MANAGER-") + deviceName.substring(deviceName.length() - 6);
    WiFi.softAP(apName.c_str(), kApPassword);
    telemetryAuth.load();
    const IPAddress ip = WiFi.softAPIP();
    dns.start(53, "*", ip);
    web.begin();
    if (esp_lv_adapter_lock(-1) == ESP_OK) {
        showSetup(apName.c_str(), kApPassword, ip.toString().c_str());
        esp_lv_adapter_unlock();
    }
}

void readWifiProfile(Preferences &settings, const char *key, WifiProfile &profile)
{
    if (settings.getBytesLength(key) == sizeof(profile)) {
        settings.getBytes(key, &profile, sizeof(profile));
        profile.ssid[sizeof(profile.ssid) - 1] = '\0';
        profile.password[sizeof(profile.password) - 1] = '\0';
    }
}

bool connectWifiProfile(const WifiProfile &profile)
{
    if (!profile.ssid[0]) return false;
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);
    WiFi.disconnect(false, false);
    WiFi.begin(profile.ssid, profile.password);
    const uint32_t started = millis();
    while (millis() - started < 15'000) {
        if (WiFi.status() == WL_CONNECTED && WiFi.SSID() == profile.ssid) return true;
        delay(100);
    }
    return false;
}

bool connectWifi()
{
    Preferences settings;
    WifiProfile current, candidate;
    if (settings.begin("pc_stats", true)) {
        readWifiProfile(settings, "wifi", current);
        readWifiProfile(settings, "wifi_next", candidate);
        settings.end();
    }
    if (!current.ssid[0] && settings.begin("keryx_wifi", true)) {
        strlcpy(current.ssid, settings.getString("ssid", "").c_str(), sizeof(current.ssid));
        strlcpy(current.password, settings.getString("password", "").c_str(), sizeof(current.password));
        settings.end();
    }
    WiFi.persistent(false);
    WiFi.setHostname(deviceName.c_str());
    if (candidate.ssid[0]) {
        const bool joined = connectWifiProfile(candidate);
        bool saved = false;
        if (settings.begin("pc_stats", false)) {
            saved = joined && settings.putBytes("wifi", &candidate, sizeof(candidate)) == sizeof(candidate);
            settings.remove("wifi_next");
            settings.end();
        }
        if (saved) {
            wifiChange = WifiChange::Applied;
            return true;
        }
        wifiChange = joined ? WifiChange::StorageError : WifiChange::Rejected;
    }
    return connectWifiProfile(current);
}

void startStation()
{
    telemetryAuth.load();
    stationConnected = true;
    WiFi.setAutoReconnect(true);
    displayAddress = WiFi.localIP();
    MDNS.begin(deviceName.c_str());
    MDNS.addService("http", "tcp", 80);
    web.begin();
    udpReady = udp.begin(kTelemetryPort) != 0;
    lastRetryAt = millis();
    needsRender = true;
    Serial.printf("PMN-Manager: http://%s/ | UDP %u\n", displayAddress.toString().c_str(), kTelemetryPort);
}

void maintainWifi(uint32_t now)
{
    if (WiFi.status() == WL_CONNECTED) {
        if (!stationConnected) startStation();
        else if (const IPAddress address = WiFi.localIP(); address != displayAddress) {
            displayAddress = address;
            needsRender = true;
        }
        if (!udpReady && now - lastRetryAt >= kWifiRetryMs) {
            udpReady = udp.begin(kTelemetryPort) != 0;
            lastRetryAt = now;
        }
        return;
    }
    if (stationConnected) {
        stationConnected = false;
        displayAddress = IPAddress();
        udpReady = false;
        disconnectedAt = now;
        lastRetryAt = now;
        udp.stop();
        web.stop();
        MDNS.end();
        needsRender = true;
    }
    if (now - disconnectedAt >= kWifiSetupAfterMs) {
        startSetup();
    } else if (now - lastRetryAt >= kWifiRetryMs) {
        WiFi.reconnect();
        lastRetryAt = now;
    }
}

} // namespace

void setup()
{
    Serial.begin(115200);
    Serial.println("PMN-Manager booting");
    Serial.printf("Display: ESP32-S3 data cache line size is %u bytes\n",
                  static_cast<unsigned>(CONFIG_ESP32S3_DATA_CACHE_LINE_SIZE));
    char device[24];
    snprintf(device, sizeof(device), "pmn-manager-%06llx", static_cast<unsigned long long>(ESP.getEfuseMac() & 0xFFFFFF));
    deviceName = device;

    Preferences settings;
    if (settings.begin("pc_stats", true)) {
        selected = settings.getUChar("host", 0);
        if (selected >= kHostCount) selected = 0;
        loadAutomaticOwners(settings);
        settings.end();
    }
    initDisplayHardware(kPmnDisplay);
    weather.load();
    ESP_ERROR_CHECK(esp_lv_adapter_lock(-1));
    createDashboard();
    esp_lv_adapter_unlock();
    static const AdminContext admin{portal, deviceName, selected, wifiChange, adminHost, selectHost, requestRestart,
                                    [] { return telemetryAuth.key(); }, [] { return telemetryAuth.rotate(); }, weather};
    configureAdmin(web, admin);
    if (connectWifi()) startStation();
    else startSetup();
}

void loop()
{
    if (portal) {
        dns.processNextRequest();
        web.handleClient();
        weatherNeedsRender |= weather.poll(millis(), false);
        const uint64_t clockNowMs = static_cast<uint64_t>(esp_timer_get_time()) / 1000;
        if ((dashboardClockDue(clockNowMs) || weatherNeedsRender) && esp_lv_adapter_lock(100) == ESP_OK) {
            updateDashboardClock(clockNowMs);
            if (weatherNeedsRender) updateDashboardWeather(weather.view());
            weatherNeedsRender = false;
            esp_lv_adapter_unlock();
        }
    } else {
        maintainWifi(millis());
        if (stationConnected) web.handleClient();
        if (udpReady && readTelemetry()) samplePending = true;
        const uint32_t now = millis();
        weatherNeedsRender |= weather.poll(now, stationConnected);
        const uint64_t clockNowMs = static_cast<uint64_t>(esp_timer_get_time()) / 1000;
        const Host &host = hosts[selected];
        const bool online = stationConnected && slots.active(selected, now);
        const bool refreshDue = samplePending && now - renderedAt >= kDashboardRefreshMs;
        needsRender |= online != renderedOnline;
        const bool updatePc = needsRender || refreshDue || dashboardClockDue(clockNowMs);
        if (!portal && (updatePc || weatherNeedsRender) && esp_lv_adapter_lock(100) == ESP_OK) {
            if (updatePc) {
                const String address = displayAddress != IPAddress() ? displayAddress.toString() : String();
                updateDashboard(selected, host.seen ? &host.latest : nullptr, online, address.c_str(), online && samplePending, clockNowMs);
                renderedOnline = online;
                renderedAt = now;
                samplePending = false;
                needsRender = false;
            }
            if (weatherNeedsRender) updateDashboardWeather(weather.view());
            weatherNeedsRender = false;
            esp_lv_adapter_unlock();
        }
    }
    const uint32_t now = millis();
    const bool restarting = restartAt && static_cast<int32_t>(now - restartAt) >= 0;
    saveAutomaticOwners(now, restarting);
    if (restarting) ESP.restart();
    delay(2);
}

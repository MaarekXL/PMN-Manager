#include "pc_stats.h"

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DNSServer.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <sdkconfig.h>

#include <cmath>
#include <cstdlib>
#include <cstring>

#include "display_hardware.h"
#include "esp_lv_adapter_arduino.h"
#include "pmn_admin.h"

namespace {
using namespace pc_stats;

constexpr char kApPassword[] = "pmnmanager";
constexpr size_t kPacketSize = 1024;
constexpr uint32_t kWifiRetryMs = 10'000;
constexpr uint32_t kWifiSetupAfterMs = 90'000;
constexpr uint32_t kDashboardRefreshMs = 1'000;
// At 14 MHz, each 820-clock line takes 58.6 us, giving DMA more time to refill.
constexpr DisplayHardwareConfig kPmnDisplay{20, 14'000'000, true};
static_assert(CONFIG_ESP32S3_DATA_CACHE_LINE_SIZE == 64,
              "PMN-Manager requires the ESP-IDF SDK built with 64-byte data cache lines");

struct Host {
    Sample latest;
    uint32_t receivedAt = 0;
    bool seen = false;
    IPAddress address;

    bool online(uint32_t now) const
    {
        return seen && now - receivedAt < kTimeoutMs;
    }
};

Host hosts[kHostCount];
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
uint32_t renderedAt = 0;
uint32_t disconnectedAt = 0;
uint32_t lastRetryAt = 0;
uint32_t restartAt = 0;
WifiChange wifiChange = WifiChange::None;
String displayAddress;
String deviceName;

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

bool decodePacket(const char *packet, size_t size, unsigned &id, Sample &sample)
{
    JsonDocument document;
    if (deserializeJson(document, packet, size, DeserializationOption::NestingLimit(4)) ||
        !document["v"].is<unsigned>() || document["v"].as<unsigned>() != 1 ||
        !document["id"].is<unsigned>()) {
        return false;
    }
    id = document["id"].as<unsigned>();
    if (id >= kHostCount) return false;
    copyText(document["name"], sample.name, sizeof(sample.name));
    if (!sample.name[0]) return false;
    copyText(document["system"], sample.system, sizeof(sample.system));
    copyText(document["clock"], sample.clock, sizeof(sample.clock));
    const JsonVariantConst cpu = document["cpu"];
    const JsonVariantConst gpu = document["gpu"];
    const JsonVariantConst ram = document["ram"];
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
    constexpr float maxGiB = 16'777'216;
    sample.ramUsed = readNumber(ram["used"], 0, maxGiB);
    sample.ramTotal = readNumber(ram["total"], 0, maxGiB);
    sample.diskUsed = readNumber(disk["used"], 0, maxGiB);
    sample.diskTotal = readNumber(disk["total"], 0, maxGiB);
    sample.download = readNumber(network["rx"], 0, 1'000'000);
    sample.upload = readNumber(network["tx"], 0, 1'000'000);
    sample.battery = readNumber(battery["pct"], 0, 100);
    sample.onAc = battery["ac"].is<bool>() && battery["ac"].as<bool>();
    sample.fan = readNumber(document["fan"], 0, 100'000);
    sample.uptime = document["uptime"].is<uint32_t>() ? document["uptime"].as<uint32_t>() : 0;
    return true;
}

bool readTelemetry()
{
    bool newSelectedSample = false;
    for (unsigned packetCount = 0; packetCount < 8; ++packetCount) {
        const int size = udp.parsePacket();
        if (size <= 0) break;
        if (size >= static_cast<int>(kPacketSize)) {
            while (udp.available()) udp.read();
            continue;
        }
        char packet[kPacketSize];
        if (udp.read(packet, size) != size) continue;
        unsigned id;
        Sample sample;
        if (!decodePacket(packet, size, id, sample)) continue;
        hosts[id] = {sample, millis(), true, udp.remoteIP()};
        newSelectedSample |= id == selected;
    }
    return newSelectedSample;
}

AdminHost adminHost(unsigned id)
{
    const Host &host = hosts[id];
    const uint32_t now = millis();
    return {host.latest.name, host.seen, stationConnected && host.online(now), host.address,
            host.seen ? (now - host.receivedAt) / 1000 : 0};
}

bool selectHost(unsigned id)
{
    if (selected == id) return true;
    Preferences settings;
    if (!settings.begin("pc_stats", false) || settings.putUChar("host", id) != 1) return false;
    selected = id;
    samplePending = hosts[id].online(millis());
    needsRender = true;
    return true;
}

void requestRestart()
{
    restartAt = millis() + 1500;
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
    stationConnected = true;
    WiFi.setAutoReconnect(true);
    displayAddress = WiFi.localIP().toString();
    MDNS.begin(deviceName.c_str());
    MDNS.addService("http", "tcp", 80);
    web.begin();
    udpReady = udp.begin(kTelemetryPort) != 0;
    lastRetryAt = millis();
    needsRender = true;
    Serial.printf("PMN-Manager: http://%s/ | UDP %u\n", displayAddress.c_str(), kTelemetryPort);
}

void maintainWifi(uint32_t now)
{
    if (WiFi.status() == WL_CONNECTED) {
        if (!stationConnected) startStation();
        if (!udpReady && now - lastRetryAt >= kWifiRetryMs) {
            udpReady = udp.begin(kTelemetryPort) != 0;
            lastRetryAt = now;
        }
        return;
    }
    if (stationConnected) {
        stationConnected = false;
        udpReady = false;
        disconnectedAt = now;
        lastRetryAt = now;
        displayAddress = "";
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
        settings.end();
    }
    initDisplayHardware(kPmnDisplay);
    ESP_ERROR_CHECK(esp_lv_adapter_lock(-1));
    createDashboard();
    esp_lv_adapter_unlock();
    static const AdminContext admin{portal, deviceName, selected, wifiChange, adminHost, selectHost, requestRestart};
    configureAdmin(web, admin);
    if (connectWifi()) startStation();
    else startSetup();
}

void loop()
{
    if (portal) {
        dns.processNextRequest();
        web.handleClient();
    } else {
        maintainWifi(millis());
        if (stationConnected) web.handleClient();
        if (udpReady && readTelemetry()) samplePending = true;
        const uint32_t now = millis();
        const Host &host = hosts[selected];
        const bool online = stationConnected && host.online(now);
        const bool refreshDue = samplePending && now - renderedAt >= kDashboardRefreshMs;
        needsRender |= online != renderedOnline;
        if (!portal && (needsRender || refreshDue) && esp_lv_adapter_lock(100) == ESP_OK) {
            updateDashboard(selected, host.seen ? &host.latest : nullptr, online, displayAddress.c_str(), online && samplePending);
            esp_lv_adapter_unlock();
            renderedOnline = online;
            renderedAt = now;
            samplePending = false;
            needsRender = false;
        }
    }
    if (restartAt && static_cast<int32_t>(millis() - restartAt) >= 0) ESP.restart();
    delay(2);
}

#pragma once

#include <Arduino.h>
#include <WebServer.h>

namespace pc_stats {

struct WifiProfile {
    char ssid[33] = {};
    char password[65] = {};
};

enum class WifiChange {
    None,
    Applied,
    Rejected,
    StorageError,
};

struct AdminHost {
    const char *name;
    bool seen;
    bool online;
    IPAddress address;
    uint32_t lastSeenSeconds;
    bool reserved;
    IPAddress conflict;
};

struct AdminContext {
    const bool &setup;
    const String &deviceName;
    const unsigned &selected;
    const WifiChange &wifiChange;
    AdminHost (*host)(unsigned id);
    bool (*selectHost)(unsigned id);
    void (*requestRestart)();
    const char *(*telemetryKey)();
    bool (*rotateTelemetryKey)();
};

void configureAdmin(WebServer &server, const AdminContext &context);

} // namespace pc_stats

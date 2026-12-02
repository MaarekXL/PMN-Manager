#pragma once

#include <cstdint>

namespace pc_stats {

struct WeatherView;

constexpr uint16_t kTelemetryPort = 42100;
constexpr uint32_t kTimeoutMs = 10'000;
constexpr unsigned kHostCount = 16;

struct Sample {
    char name[49] = {};
    char system[33] = {};
    char cpu[49] = {};
    char gpu[49] = {};
    char clock[9] = {};
    float cpuLoad = -1;
    float cpuTemp = -999;
    float cpuMhz = -1;
    float cpuWatts = -1;
    float gpuLoad = -1;
    float gpuTemp = -999;
    float gpuMhz = -1;
    float gpuWatts = -1;
    float ramUsed = -1;
    float ramTotal = -1;
    float vramUsed = -1;
    float vramTotal = -1;
    float gpuReclaimableMiB = -1;
    float diskUsed = -1;
    float diskTotal = -1;
    float download = -1;
    float upload = -1;
    float battery = -1;
    float fan = -1;
    bool hasBattery = false;
    bool onAc = false;
    uint32_t uptime = 0;
};

void createDashboard();
void showSetup(const char *network, const char *password, const char *address);
bool dashboardClockDue(uint64_t nowMs);
void updateDashboardClock(uint64_t nowMs);
void updateDashboardWeather(const WeatherView &weather);
void updateDashboard(unsigned id, const Sample *sample, bool online, const char *address, bool fresh, uint64_t nowMs);

} // namespace pc_stats

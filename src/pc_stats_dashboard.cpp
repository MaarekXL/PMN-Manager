#include "pc_stats.h"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <lvgl.h>

namespace pc_stats {
namespace {

constexpr uint32_t kRed = 0xE5112E;
constexpr uint32_t kRedText = 0xFF5F73;
constexpr uint32_t kCyan = 0x22E5EA;
constexpr uint32_t kText = 0xEDEFF3;
constexpr uint32_t kMuted = 0x9AA3B8;
constexpr uint32_t kBackground = 0x060A18;
constexpr uint32_t kPanel = 0x0D1530;
constexpr uint32_t kTrack = 0x303951;

#include "pmn_mark.inc"

constexpr lv_image_dsc_t kPmnMark = [] {
    lv_image_dsc_t image{};
    image.header.magic = LV_IMAGE_HEADER_MAGIC;
    image.header.cf = LV_COLOR_FORMAT_ARGB8888;
    image.header.w = 36;
    image.header.h = 38;
    image.header.stride = 36 * 4;
    image.data_size = sizeof(kPmnMarkPixels);
    image.data = kPmnMarkPixels;
    return image;
}();

struct Gauge {
    lv_obj_t *label;
    lv_obj_t *bar;
};

struct Chart {
    lv_obj_t *object;
    lv_chart_series_t *series;
};

struct Processor {
    lv_obj_t *name;
    lv_obj_t *temperature;
    lv_obj_t *details;
    Gauge load;
    Chart history;
};

Processor cpu, gpu;
Gauge ram, disk;
Chart network;
lv_chart_series_t *uploadHistory;
lv_obj_t *clockLabel, *batteryLabel, *acLabel, *statusLabel, *footer, *hostName, *systemInfo;
lv_obj_t *downloadLabel, *uploadLabel, *setupCard, *setupHelp;
bool wasOnline = false;
unsigned previousHost = kHostCount;

lv_color_t color(uint32_t value)
{
    return lv_color_hex(value);
}

lv_obj_t *panel(lv_obj_t *parent, int x, int y, int width, int height, uint32_t border)
{
    lv_obj_t *object = lv_obj_create(parent);
    lv_obj_remove_style_all(object);
    lv_obj_clear_flag(object, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(object, x, y);
    lv_obj_set_size(object, width, height);
    lv_obj_set_style_bg_color(object, color(kPanel), 0);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(object, color(border), 0);
    lv_obj_set_style_border_width(object, 1, 0);
    lv_obj_set_style_radius(object, 5, 0);
    return object;
}

lv_obj_t *label(lv_obj_t *parent, int x, int y, const char *text, uint32_t ink = kText,
                const lv_font_t *font = &lv_font_unscii_16, int width = 0)
{
    lv_obj_t *object = lv_label_create(parent);
    lv_obj_set_pos(object, x, y);
    lv_obj_set_style_text_font(object, font, 0);
    lv_obj_set_style_text_color(object, color(ink), 0);
    lv_label_set_text(object, text);
    if (width > 0) {
        lv_obj_set_width(object, width);
        lv_obj_set_height(object, lv_font_get_line_height(font));
        lv_label_set_long_mode(object, LV_LABEL_LONG_DOT);
    }
    return object;
}

void setText(lv_obj_t *object, const char *text)
{
    const char *current = lv_label_get_text(object);
    if (!current || std::strcmp(current, text) != 0) lv_label_set_text(object, text);
}

void setHidden(lv_obj_t *object, bool hidden)
{
    if (lv_obj_has_flag(object, LV_OBJ_FLAG_HIDDEN) == hidden) return;
    if (hidden) lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_clear_flag(object, LV_OBJ_FLAG_HIDDEN);
}

template <typename... Args>
void formatted(lv_obj_t *object, const char *format, Args... args)
{
    char text[144];
    snprintf(text, sizeof(text), format, args...);
    setText(object, text);
}

lv_obj_t *bar(lv_obj_t *parent, int x, int y, int width, uint32_t accent)
{
    lv_obj_t *object = lv_bar_create(parent);
    lv_obj_remove_style_all(object);
    lv_obj_set_pos(object, x, y);
    lv_obj_set_size(object, width, 8);
    lv_obj_set_style_bg_color(object, color(kTrack), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(object, color(accent), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, LV_PART_INDICATOR);
    return object;
}

Chart chart(lv_obj_t *parent, int x, int y, int width, int height, uint32_t accent, int max)
{
    lv_obj_t *object = lv_chart_create(parent);
    lv_obj_set_pos(object, x, y);
    lv_obj_set_size(object, width, height);
    lv_chart_set_type(object, LV_CHART_TYPE_LINE);
    lv_chart_set_point_count(object, 30);
    lv_chart_set_axis_range(object, LV_CHART_AXIS_PRIMARY_Y, 0, max);
    lv_chart_set_div_line_count(object, 2, 5);
    lv_obj_set_style_pad_all(object, 2, 0);
    lv_obj_set_style_bg_color(object, color(kBackground), 0);
    lv_obj_set_style_border_color(object, color(kTrack), 0);
    lv_obj_set_style_border_width(object, 1, 0);
    lv_obj_set_style_radius(object, 0, 0);
    lv_obj_set_style_line_color(object, color(kTrack), LV_PART_MAIN);
    lv_obj_set_style_line_width(object, 2, LV_PART_ITEMS);
    lv_obj_set_style_width(object, 0, LV_PART_INDICATOR);
    lv_obj_set_style_height(object, 0, LV_PART_INDICATOR);
    return {object, lv_chart_add_series(object, color(accent), LV_CHART_AXIS_PRIMARY_Y)};
}

Processor addProcessor(lv_obj_t *screen, int x, const char *title, uint32_t accent)
{
    lv_obj_t *card = panel(screen, x, 55, 379, 148, accent);
    label(card, 13, 12, title, kMuted);
    auto *name = label(card, 74, 12, "--", accent, &lv_font_montserrat_18, 290);
    auto *temp = label(card, 13, 37, "-- °C", accent, &lv_font_montserrat_48);
    auto *load = label(card, 239, 49, "--%", accent, &lv_font_montserrat_32);
    auto *details = label(card, 13, 99, "-- W", kMuted, &lv_font_montserrat_18, 176);
    return {name, temp, details, {load, bar(card, 13, 124, 170, accent)},
            chart(card, 196, 94, 169, 40, accent, 100)};
}

Gauge addCapacity(lv_obj_t *screen, int x, const char *title, uint32_t accent)
{
    lv_obj_t *card = panel(screen, x, 215, 379, 87, accent);
    label(card, 13, 11, title, kMuted);
    auto *value = label(card, 13, 31, "--", accent, &lv_font_montserrat_24);
    return {value, bar(card, 13, 67, 351, accent)};
}

void setGauge(Gauge gauge, float value)
{
    lv_bar_set_value(gauge.bar, static_cast<int32_t>(std::clamp(value, 0.0F, 100.0F)), LV_ANIM_OFF);
}

void setProcessor(Processor processor, const char *name, float load, float temp, float mhz, float watts, bool fresh)
{
    char power[24] = "-- W";
    char frequency[24] = "-- GHz";
    if (watts >= 0) {
        snprintf(power, sizeof(power), "%.1f W", watts);
    }
    if (mhz >= 0) {
        snprintf(frequency, sizeof(frequency), "%.2f GHz", mhz / 1000);
    }
    setText(processor.name, name[0] ? name : "--");
    if (temp > -100) {
        formatted(processor.temperature, "%.0f °C", temp);
    } else {
        setText(processor.temperature, "-- °C");
    }
    if (load >= 0) {
        formatted(processor.load.label, "%.0f%%", load);
    } else {
        setText(processor.load.label, "--%");
    }
    formatted(processor.details, "%s  %s", power, frequency);
    setGauge(processor.load, load);
    if (fresh) {
        lv_chart_set_next_value(processor.history.object, processor.history.series,
                                load >= 0 ? static_cast<int32_t>(load) : LV_CHART_POINT_NONE);
    }
}

void setCapacity(Gauge gauge, float used, float total)
{
    if (used < 0 || total <= 0) {
        setText(gauge.label, "--");
        setGauge(gauge, 0);
        return;
    }
    const float percent = std::clamp(100 * used / total, 0.0F, 100.0F);
    formatted(gauge.label, "%.1f / %.1f GiB    %.0f%%", used, total, percent);
    setGauge(gauge, percent);
}

void clearHistory()
{
    for (auto item : {cpu.history, gpu.history, network, Chart{network.object, uploadHistory}}) {
        lv_chart_set_all_values(item.object, item.series, LV_CHART_POINT_NONE);
    }
    lv_chart_set_axis_range(network.object, LV_CHART_AXIS_PRIMARY_Y, 0, 1000);
}

int32_t networkPoint(float rate)
{
    return rate < 0 ? LV_CHART_POINT_NONE : static_cast<int32_t>(rate * 100);
}

const char *batteryIcon(float percent)
{
    if (percent >= 88) return LV_SYMBOL_BATTERY_FULL;
    if (percent >= 63) return LV_SYMBOL_BATTERY_3;
    if (percent >= 38) return LV_SYMBOL_BATTERY_2;
    if (percent >= 13) return LV_SYMBOL_BATTERY_1;
    return LV_SYMBOL_BATTERY_EMPTY;
}

} // namespace

void createDashboard()
{
    lv_obj_t *screen = lv_screen_active();
    lv_obj_set_style_bg_color(screen, color(kBackground), 0);
    lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
    lv_obj_clear_flag(screen, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *mark = lv_image_create(screen);
    lv_image_set_src(mark, &kPmnMark);
    lv_obj_set_pos(mark, 15, 2);
    label(screen, 62, 8, "PMN-Manager", kText, &lv_font_montserrat_24);
    clockLabel = label(screen, 367, 15, "--:--:--");
    statusLabel = label(screen, 528, 15, "OFFLINE", kRedText);
    batteryLabel = label(screen, 638, 11, "", kCyan, &lv_font_montserrat_20, 116);
    lv_obj_set_style_text_align(batteryLabel, LV_TEXT_ALIGN_RIGHT, 0);
    acLabel = label(screen, 765, 11, LV_SYMBOL_CHARGE, kText, &lv_font_montserrat_20);
    lv_obj_add_flag(acLabel, LV_OBJ_FLAG_HIDDEN);
    panel(screen, 15, 41, 385, 1, kRed);
    panel(screen, 400, 41, 385, 1, kCyan);
    cpu = addProcessor(screen, 15, "CPU", kRedText);
    gpu = addProcessor(screen, 406, "GPU", kCyan);
    ram = addCapacity(screen, 15, "RAM", kRedText);
    disk = addCapacity(screen, 406, "STORAGE", kCyan);

    lv_obj_t *netCard = panel(screen, 15, 314, 454, 123, kRed);
    label(netCard, 13, 11, "NETWORK", kMuted);
    downloadLabel = label(netCard, 13, 42, "RX  -- MB/s", kRedText, &lv_font_montserrat_18, 141);
    uploadLabel = label(netCard, 13, 74, "TX  -- MB/s", kCyan, &lv_font_montserrat_18, 141);
    network = chart(netCard, 160, 29, 279, 77, kRedText, 1000);
    uploadHistory = lv_chart_add_series(network.object, color(kCyan), LV_CHART_AXIS_PRIMARY_Y);

    lv_obj_t *system = panel(screen, 481, 314, 304, 123, kCyan);
    label(system, 13, 11, "SYSTEM", kMuted);
    hostName = label(system, 13, 35, "PC 0", kText, &lv_font_montserrat_20, 277);
    systemInfo = label(system, 13, 64, "", kText, &lv_font_montserrat_18, 277);
    lv_obj_set_height(systemInfo, 50);

    panel(screen, 15, 449, 485, 1, kRed);
    panel(screen, 500, 449, 285, 1, kCyan);
    footer = label(screen, 16, 457, "Connecting to Wi-Fi...", kMuted, &lv_font_unscii_16, 768);
    setupCard = panel(screen, 147, 131, 506, 211, kCyan);
    label(setupCard, 24, 21, "Wi-Fi setup", kCyan, &lv_font_montserrat_32);
    setupHelp = label(setupCard, 24, 78, "", kText, &lv_font_montserrat_18);
    lv_obj_add_flag(setupCard, LV_OBJ_FLAG_HIDDEN);
    clearHistory();
}

void showSetup(const char *networkName, const char *password, const char *address)
{
    formatted(setupHelp, "Join %s\nPassword: %s\nOpen http://%s", networkName, password, address);
    setHidden(setupCard, false);
    setText(statusLabel, "WI-FI SETUP");
    lv_obj_set_style_text_color(statusLabel, color(kCyan), 0);
}

void updateDashboard(unsigned id, const Sample *sample, bool online, const char *address, bool fresh)
{
    static const Sample empty;
    const Sample &data = online ? *sample : empty;
    if (id != previousHost || (wasOnline && !online)) {
        clearHistory();
    }
    wasOnline = online;
    previousHost = id;
    setHidden(setupCard, true);
    setText(statusLabel, online ? "ONLINE" : "OFFLINE");
    const lv_color_t statusColor = color(online ? kCyan : kRedText);
    if (!lv_color_eq(lv_obj_get_style_text_color(statusLabel, LV_PART_MAIN), statusColor)) {
        lv_obj_set_style_text_color(statusLabel, statusColor, 0);
    }
    setText(clockLabel, data.clock[0] ? data.clock : "--:--:--");
    if (data.battery >= 0) {
        formatted(batteryLabel, "%s %.0f%%", batteryIcon(data.battery), data.battery);
    } else {
        setText(batteryLabel, "");
    }
    setHidden(acLabel, !data.onAc || data.battery < 0);

    setProcessor(cpu, data.cpu, data.cpuLoad, data.cpuTemp, data.cpuMhz, data.cpuWatts, fresh);
    setProcessor(gpu, data.gpu, data.gpuLoad, data.gpuTemp, data.gpuMhz, data.gpuWatts, fresh);
    setCapacity(ram, data.ramUsed, data.ramTotal);
    setCapacity(disk, data.diskUsed, data.diskTotal);
    if (data.download >= 0) formatted(downloadLabel, "RX  %.2f MB/s", data.download);
    else setText(downloadLabel, "RX  -- MB/s");
    if (data.upload >= 0) formatted(uploadLabel, "TX  %.2f MB/s", data.upload);
    else setText(uploadLabel, "TX  -- MB/s");
    if (fresh) {
        const int32_t down = networkPoint(data.download);
        const int32_t up = networkPoint(data.upload);
        lv_chart_set_axis_range(network.object, LV_CHART_AXIS_PRIMARY_Y, 0, std::max<int32_t>({1000, down, up}));
        lv_chart_set_next_value(network.object, network.series, down);
        lv_chart_set_next_value(network.object, uploadHistory, up);
    }

    if (sample && sample->name[0]) formatted(hostName, "PC %u  %s", id, sample->name);
    else formatted(hostName, "PC %u", id);
    char fan[32] = "FAN -- RPM";
    if (data.fan >= 0) snprintf(fan, sizeof(fan), "FAN %.0f RPM", data.fan);
    if (online) {
        formatted(systemInfo, "%s\nUP %uh %02um | %s", data.system,
                  static_cast<unsigned>(data.uptime / 3600), static_cast<unsigned>((data.uptime / 60) % 60), fan);
    } else {
        setText(systemInfo, "Waiting for telemetry");
    }
    if (address && address[0]) formatted(footer, "SETTINGS  http://%s", address);
    else setText(footer, "Wi-Fi disconnected");
}

} // namespace pc_stats

#include "pc_stats.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <lvgl.h>

#include "dashboard_clock.h"

extern "C" {
LV_FONT_DECLARE(pmn_wordmark)
LV_FONT_DECLARE(pmn_processor)
LV_FONT_DECLARE(pmn_heading)
LV_FONT_DECLARE(pmn_body)
LV_FONT_DECLARE(pmn_temperature)
LV_FONT_DECLARE(pmn_load)
LV_FONT_DECLARE(pmn_clock)
LV_FONT_DECLARE(pmn_readout)
}

namespace pc_stats {
namespace {

constexpr uint32_t kRed = 0xFF4258;
constexpr uint32_t kCyan = 0x22E5EA;
constexpr uint32_t kText = 0xEDEFF3;
constexpr uint32_t kMuted = 0xB9C9D8;
constexpr uint32_t kBackground = 0x060A18;
constexpr uint32_t kCpuPanel = 0x1C0912;
constexpr uint32_t kGpuPanel = 0x061924;
constexpr uint32_t kPanel = 0x091524;
constexpr uint32_t kOutline = 0x577793;
constexpr uint32_t kTrack = 0x284058;
constexpr int kTileTextWidth = 170;

#include "pmn_mark.inc"

constexpr lv_image_dsc_t kPmnMark = [] {
    lv_image_dsc_t image{};
    image.header.magic = LV_IMAGE_HEADER_MAGIC;
    image.header.cf = LV_COLOR_FORMAT_ARGB8888;
    image.header.w = kPmnMarkWidth;
    image.header.h = kPmnMarkHeight;
    image.header.stride = kPmnMarkWidth * 4;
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
    lv_obj_t *unit;
    lv_obj_t *load;
    Chart history;
};

Processor cpu, gpu;
Gauge ram, vram, disk;
lv_obj_t *storageCapacity, *downloadLabel, *uploadLabel, *clockLabel, *statusLabel;
lv_obj_t *batteryIconLabel, *batteryPercentLabel, *acLabel, *setupCard, *setupHelp;
DashboardClock dashboardClock;
int displayedMinute = -1;
bool wasOnline = false;
unsigned previousHost = kHostCount;

lv_color_t color(uint32_t value)
{
    return lv_color_hex(value);
}

lv_obj_t *flat(lv_obj_t *parent, int x, int y, int width, int height, uint32_t fill)
{
    lv_obj_t *object = lv_obj_create(parent);
    lv_obj_remove_style_all(object);
    lv_obj_clear_flag(object, static_cast<lv_obj_flag_t>(LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE));
    lv_obj_set_pos(object, x, y);
    lv_obj_set_size(object, width, height);
    lv_obj_set_style_bg_color(object, color(fill), 0);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, 0);
    return object;
}

void drawCutCorner(lv_event_t *event)
{
    constexpr int cut = 14;
    lv_layer_t *layer = lv_event_get_layer(event);
    lv_obj_t *object = lv_event_get_target_obj(event);
    lv_area_t bounds;
    lv_obj_get_coords(object, &bounds);

    lv_draw_triangle_dsc_t corner;
    lv_draw_triangle_dsc_init(&corner);
    corner.color = color(kBackground);
    // Cover the outer edge too, so raster antialiasing cannot leave a vertical stub.
    corner.p[0] = {bounds.x2 - cut - 2, bounds.y1 - 2};
    corner.p[1] = {bounds.x2 + 2, bounds.y1 - 2};
    corner.p[2] = {bounds.x2 + 2, bounds.y1 + cut + 2};
    lv_draw_triangle(layer, &corner);

    lv_draw_line_dsc_t diagonal;
    lv_draw_line_dsc_init(&diagonal);
    diagonal.color = lv_obj_get_style_border_color(object, LV_PART_MAIN);
    diagonal.width = lv_obj_get_style_border_width(object, LV_PART_MAIN);
    diagonal.p1 = {bounds.x2 - cut, bounds.y1};
    diagonal.p2 = {bounds.x2, bounds.y1 + cut};
    lv_draw_line(layer, &diagonal);
}

lv_obj_t *panel(lv_obj_t *parent, int x, int y, int width, int height, uint32_t fill,
                uint32_t border, int borderWidth = 1, bool cut = true)
{
    auto *object = flat(parent, x, y, width, height, fill);
    lv_obj_set_style_border_color(object, color(border), 0);
    lv_obj_set_style_border_width(object, borderWidth, 0);
    if (cut) lv_obj_add_event_cb(object, drawCutCorner, LV_EVENT_DRAW_MAIN_END, nullptr);
    return object;
}

lv_obj_t *label(lv_obj_t *parent, int x, int y, const char *text, const lv_font_t *font,
                uint32_t ink = kText, int width = 0, lv_text_align_t align = LV_TEXT_ALIGN_LEFT)
{
    lv_obj_t *object = lv_label_create(parent);
    lv_obj_set_pos(object, x, y);
    lv_obj_set_style_text_font(object, font, 0);
    lv_obj_set_style_text_color(object, color(ink), 0);
    lv_obj_set_style_text_align(object, align, 0);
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

int textWidth(const char *text, const lv_font_t *font)
{
    lv_point_t size;
    lv_text_get_size(&size, text, font, 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return size.x;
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
    lv_obj_set_size(object, width, 11);
    lv_obj_set_style_bg_color(object, color(kTrack), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(object, color(accent), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(object, LV_OPA_COVER, LV_PART_INDICATOR);
    return object;
}

Chart chart(lv_obj_t *parent, int x, int y, int width, int height, uint32_t accent)
{
    auto *object = lv_chart_create(parent);
    lv_obj_remove_style_all(object);
    lv_obj_clear_flag(object, static_cast<lv_obj_flag_t>(LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE));
    lv_obj_set_pos(object, x, y);
    lv_obj_set_size(object, width, height);
    lv_chart_set_type(object, LV_CHART_TYPE_LINE);
    lv_chart_set_point_count(object, 30);
    lv_chart_set_axis_range(object, LV_CHART_AXIS_PRIMARY_Y, 0, 100);
    lv_chart_set_div_line_count(object, 3, 7);
    lv_obj_set_style_border_color(object, color(kOutline), LV_PART_MAIN);
    lv_obj_set_style_border_width(object, 1, LV_PART_MAIN);
    lv_obj_set_style_border_side(object, static_cast<lv_border_side_t>(LV_BORDER_SIDE_LEFT | LV_BORDER_SIDE_BOTTOM),
                                 LV_PART_MAIN);
    lv_obj_set_style_line_color(object, color(kTrack), LV_PART_MAIN);
    lv_obj_set_style_line_opa(object, LV_OPA_60, LV_PART_MAIN);
    lv_obj_set_style_line_width(object, 1, LV_PART_MAIN);
    lv_obj_set_style_line_width(object, 2, LV_PART_ITEMS);
    lv_obj_set_style_width(object, 0, LV_PART_INDICATOR);
    lv_obj_set_style_height(object, 0, LV_PART_INDICATOR);
    return {object, lv_chart_add_series(object, color(accent), LV_CHART_AXIS_PRIMARY_Y)};
}

Processor addProcessor(lv_obj_t *screen, int x, const char *title, uint32_t accent, uint32_t fill)
{
    auto *card = panel(screen, x, 70, 386, 230, fill, accent, 2);
    label(card, 14, 13, title, &pmn_processor, accent);
    flat(card, 116, 12, 1, 26, kOutline);
    auto *name = label(card, 130, 16, "--", &pmn_body, kText, 238);
    auto *temperature = label(card, 15, 62, "--", &pmn_temperature);
    auto *unit = label(card, 142, 71, "°C", &pmn_clock);
    flat(card, 242, 66, 1, 79, kOutline);
    auto *load = label(card, 245, 87, "--%", &pmn_load, kText, 133, LV_TEXT_ALIGN_CENTER);
    return {name, temperature, unit, load, chart(card, 16, 161, 350, 52, accent)};
}

lv_obj_t *tile(lv_obj_t *screen, int x, const char *title, uint32_t accent)
{
    auto *card = panel(screen, x, 312, 190, 149, kPanel, kOutline);
    auto *bullet = flat(card, 12, 17, 9, 9, accent);
    lv_obj_set_style_radius(bullet, LV_RADIUS_CIRCLE, 0);
    label(card, 29, 13, title, &pmn_heading);
    return card;
}

Gauge addCapacity(lv_obj_t *screen, int x, const char *title, uint32_t accent)
{
    auto *card = tile(screen, x, title, accent);
    return {label(card, 12, 50, "--", &pmn_readout, kText, kTileTextWidth), bar(card, 12, 109, 164, accent)};
}

void setProcessor(const Processor &processor, const char *name, float load, float temp, bool fresh)
{
    setText(processor.name, name[0] ? name : "--");
    char reading[12] = "--";
    if (temp > -100) snprintf(reading, sizeof(reading), "%.0f", temp);
    if (std::strcmp(lv_label_get_text(processor.temperature), reading) != 0) {
        setText(processor.temperature, reading);
        const auto unitX = 15 + textWidth(reading, &pmn_temperature) + 2;
        lv_obj_set_x(processor.unit, unitX);
    }
    setHidden(processor.unit, temp <= -100);
    if (load >= 0) formatted(processor.load, "%.0f%%", load);
    else setText(processor.load, "--%");
    if (fresh) {
        lv_chart_set_next_value(processor.history.object, processor.history.series,
                                load >= 0 ? static_cast<int32_t>(load) : LV_CHART_POINT_NONE);
    }
}

void writeCapacity(lv_obj_t *value, float used, float total, const lv_font_t *preferredFont)
{
    if (used < 0 || total <= 0) {
        setText(value, "--");
        return;
    }
    const bool terabytes = total >= 10'000;
    const float unit = terabytes ? 1024 : 1;
    const float usedInUnit = used / unit;
    const float totalInUnit = total / unit;
    const int usedDigits = usedInUnit < 1000 && std::fabs(usedInUnit - std::round(usedInUnit)) >= 0.05F ? 1 : 0;
    const int totalDigits = totalInUnit < 1000 && std::fabs(totalInUnit - std::round(totalInUnit)) >= 0.05F ? 1 : 0;
    char text[64];
    snprintf(text, sizeof(text), "%.*f / %.*f %s", usedDigits, usedInUnit, totalDigits, totalInUnit, terabytes ? "TiB" : "GiB");
    const auto *font = textWidth(text, preferredFont) <= kTileTextWidth ? preferredFont : &pmn_body;
    if (lv_obj_get_style_text_font(value, LV_PART_MAIN) != font) {
        lv_obj_set_style_text_font(value, font, 0);
        lv_obj_set_height(value, lv_font_get_line_height(font));
    }
    setText(value, text);
}

void setCapacity(const Gauge &gauge, float used, float total, lv_obj_t *details = nullptr)
{
    const bool valid = used >= 0 && total > 0;
    const float percent = valid ? std::clamp(100 * used / total, 0.0F, 100.0F) : 0;
    if (details) {
        if (valid) formatted(gauge.label, "%.0f%%", percent);
        else setText(gauge.label, "--%");
        writeCapacity(details, used, total, &pmn_body);
    } else {
        writeCapacity(gauge.label, used, total, &pmn_readout);
    }
    const int level = static_cast<int>(std::round(percent));
    if (lv_bar_get_value(gauge.bar) != level) lv_bar_set_value(gauge.bar, level, LV_ANIM_OFF);
}

void setRate(lv_obj_t *object, float rate)
{
    if (rate < 0) setText(object, "-- MB/s");
    else if (rate >= 1000) formatted(object, "%.1f GB/s", rate / 1000);
    else formatted(object, "%.1f MB/s", rate);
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
    auto *screen = lv_screen_active();
    lv_obj_set_style_bg_color(screen, color(kBackground), 0);
    lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
    lv_obj_clear_flag(screen, LV_OBJ_FLAG_SCROLLABLE);

    auto *mark = lv_image_create(screen);
    lv_image_set_src(mark, &kPmnMark);
    lv_obj_set_pos(mark, 14, 4);
    flat(screen, 77, 9, 1, 40, kOutline);
    label(screen, 91, 10, "PMN-Manager", &pmn_wordmark);
    flat(screen, 455, 9, 1, 40, kOutline);
    clockLabel = label(screen, 466, 16, "--:--", &pmn_clock, kText, 102, LV_TEXT_ALIGN_CENTER);
    flat(screen, 578, 13, 1, 31, kOutline);
    statusLabel = label(screen, 580, 20, "OFFLINE", &pmn_heading, kRed, 100, LV_TEXT_ALIGN_CENTER);
    flat(screen, 681, 13, 1, 31, kOutline);
    batteryIconLabel = label(screen, 686, 15, "", &lv_font_montserrat_24, kCyan);
    batteryPercentLabel = label(screen, 717, 20, "", &pmn_readout, kText, 59, LV_TEXT_ALIGN_CENTER);
    acLabel = label(screen, 777, 15, LV_SYMBOL_CHARGE, &lv_font_montserrat_24, kRed);
    setHidden(acLabel, true);
    flat(screen, 8, 58, 784, 1, kOutline);
    flat(screen, 8, 58, 49, 1, kRed);
    flat(screen, 743, 58, 49, 1, kCyan);

    cpu = addProcessor(screen, 8, "CPU", kRed, kCpuPanel);
    gpu = addProcessor(screen, 406, "GPU", kCyan, kGpuPanel);
    ram = addCapacity(screen, 8, "RAM", kRed);
    vram = addCapacity(screen, 206, "VRAM", kCyan);
    auto *storage = tile(screen, 404, "STORAGE", kRed);
    disk = {label(storage, 12, 44, "--%", &pmn_readout, kText, 164), bar(storage, 12, 109, 164, kRed)};
    storageCapacity = label(storage, 12, 77, "--", &pmn_body, kMuted, kTileTextWidth);

    auto *network = tile(screen, 602, "NETWORK", kCyan);
    label(network, 12, 48, "↓", &pmn_readout, kCyan);
    downloadLabel = label(network, 35, 48, "-- MB/s", &pmn_readout, kText, 140);
    label(network, 12, 81, "↑", &pmn_readout, kRed);
    uploadLabel = label(network, 35, 81, "-- MB/s", &pmn_readout, kText, 140);

    setupCard = panel(screen, 135, 125, 530, 218, kPanel, kCyan, 2, false);
    label(setupCard, 24, 21, "WI-FI SETUP", &pmn_heading, kCyan);
    setupHelp = label(setupCard, 24, 65, "", &pmn_body, kText);
    lv_obj_set_style_text_line_space(setupHelp, 10, LV_PART_MAIN);
    setHidden(setupCard, true);
    for (Chart item : {cpu.history, gpu.history}) {
        lv_chart_set_all_values(item.object, item.series, LV_CHART_POINT_NONE);
    }
    setHidden(cpu.unit, true);
    setHidden(gpu.unit, true);
}

void showSetup(const char *networkName, const char *password, const char *address)
{
    formatted(setupHelp, "Join %s\nPassword: %s\nOpen http://%s", networkName, password, address);
    setHidden(setupCard, false);
    setText(statusLabel, "SETUP");
    lv_obj_set_style_text_color(statusLabel, color(kCyan), 0);
}

bool dashboardClockDue(uint64_t nowMs)
{
    return dashboardClock.minute(nowMs) != displayedMinute;
}

void updateDashboard(unsigned id, const Sample *sample, bool online, bool fresh, uint64_t nowMs)
{
    static const Sample empty;
    const Sample &data = online && sample ? *sample : empty;
    const bool changedHost = id != previousHost;
    if (changedHost || (wasOnline && !online)) {
        for (Chart item : {cpu.history, gpu.history}) {
            lv_chart_set_all_values(item.object, item.series, LV_CHART_POINT_NONE);
        }
    }
    if (online && (changedHost || fresh || !wasOnline)) dashboardClock.sync(data.clock, nowMs);
    wasOnline = online;
    previousHost = id;
    setHidden(setupCard, true);
    setText(statusLabel, online ? "ONLINE" : "OFFLINE");
    const auto statusColor = color(online ? kCyan : kRed);
    if (!lv_color_eq(lv_obj_get_style_text_color(statusLabel, LV_PART_MAIN), statusColor)) {
        lv_obj_set_style_text_color(statusLabel, statusColor, 0);
    }

    const int minute = dashboardClock.minute(nowMs);
    if (minute != displayedMinute) {
        displayedMinute = minute;
        if (minute < 0) setText(clockLabel, "--:--");
        else formatted(clockLabel, "%02d:%02d", minute / 60, minute % 60);
    }
    if (data.battery >= 0) {
        setText(batteryIconLabel, batteryIcon(data.battery));
        formatted(batteryPercentLabel, "%.0f%%", data.battery);
    } else {
        setText(batteryIconLabel, "");
        setText(batteryPercentLabel, "");
    }
    setHidden(acLabel, !data.onAc);

    setProcessor(cpu, data.cpu, data.cpuLoad, data.cpuTemp, fresh);
    setProcessor(gpu, data.gpu, data.gpuLoad, data.gpuTemp, fresh);
    setCapacity(ram, data.ramUsed, data.ramTotal);
    setCapacity(vram, data.vramUsed, data.vramTotal);
    setCapacity(disk, data.diskUsed, data.diskTotal, storageCapacity);
    setRate(downloadLabel, data.download);
    setRate(uploadLabel, data.upload);
}

} // namespace pc_stats

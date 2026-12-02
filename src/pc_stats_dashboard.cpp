#include "pc_stats.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <lvgl.h>

#include "dashboard_clock.h"
#include "weather_data.h"

extern "C" {
LV_FONT_DECLARE(pmn_wordmark)
LV_FONT_DECLARE(pmn_processor)
LV_FONT_DECLARE(pmn_heading)
LV_FONT_DECLARE(pmn_body)
LV_FONT_DECLARE(pmn_compact)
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
constexpr uint32_t kPerformancePanel = 0x180C16;
constexpr uint32_t kWeatherPanel = 0x071D2D;
constexpr uint32_t kSun = 0xFFC64A;
constexpr uint32_t kCloud = 0x9DECF5;
constexpr uint32_t kPanel = 0x091524;
constexpr uint32_t kOutline = 0x577793;
constexpr uint32_t kTrack = 0x284058;
constexpr int kTileTextWidth = 170;
constexpr int kProcessorNameWidth = 386;
constexpr int kProcessorNameHeight = 44;
constexpr int kProcessorNameLineSpace = -4;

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
    lv_obj_t *load;
    Chart history;
};

Processor cpu, gpu;
Gauge ram, vram, disk;
lv_obj_t *storageCapacity, *downloadLabel, *uploadLabel, *clockLabel, *addressLabel, *statusLabel;
lv_obj_t *graphicsMemoryNote;
lv_obj_t *batteryIconLabel, *batteryPercentLabel, *noBatteryIndicator, *acLabel, *setupCard, *setupHelp;
lv_obj_t *weatherIconObject, *weatherTemperature, *weatherCity, *weatherStatus;
WeatherIcon displayedWeatherIcon = WeatherIcon::None;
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

Processor addProcessor(lv_obj_t *card, int y, const char *title, uint32_t accent)
{
    label(card, 16, y + 3, title, &pmn_processor, accent);
    auto *name = label(card, 98, y + 1, "--", &pmn_body, kText, kProcessorNameWidth);
    lv_label_set_long_mode(name, LV_LABEL_LONG_WRAP);
    lv_obj_set_height(name, LV_SIZE_CONTENT);
    lv_obj_set_style_text_line_space(name, kProcessorNameLineSpace, 0);

    auto *temperature = label(card, 16, y + 45, "--", &pmn_load, kText, 112);
    flat(card, 133, y + 45, 1, 27, kOutline);
    auto *load = label(card, 144, y + 45, "--%", &pmn_load, kText, 96, LV_TEXT_ALIGN_CENTER);
    return {name, temperature, load, chart(card, 248, y + 43, 236, 33, accent)};
}

lv_obj_t *tile(lv_obj_t *screen, int x, const char *title, uint32_t accent)
{
    auto *card = panel(screen, x, 312, 190, 149, kPanel, kOutline);
    auto *bullet = flat(card, 12, 17, 9, 9, accent);
    lv_obj_set_style_radius(bullet, LV_RADIUS_CIRCLE, 0);
    label(card, 29, 16, title, &pmn_heading);
    return card;
}

Gauge addCapacity(lv_obj_t *card, uint32_t accent)
{
    return {label(card, 12, 50, "--", &pmn_readout, kText, kTileTextWidth), bar(card, 12, 109, 164, accent)};
}

void setProcessorName(lv_obj_t *object, const char *name)
{
    const char *text = name[0] ? name : "--";
    if (std::strcmp(lv_label_get_text(object), text) == 0) return;

    lv_point_t size;
    lv_text_get_size(&size, text, &pmn_body, 0, kProcessorNameLineSpace, kProcessorNameWidth, LV_TEXT_FLAG_NONE);
    const bool compact = size.y > kProcessorNameHeight;
    lv_obj_set_style_text_font(object, compact ? &pmn_compact : &pmn_body, 0);
    lv_obj_set_style_text_line_space(object, compact ? -2 : kProcessorNameLineSpace, 0);
    lv_label_set_text(object, text);
}

void setProcessor(const Processor &processor, const char *name, float load, float temp, bool fresh)
{
    setProcessorName(processor.name, name);
    if (temp > -100) formatted(processor.temperature, "%.0f°C", temp);
    else setText(processor.temperature, "--");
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

void setGraphicsMemory(const Sample &sample)
{
    const bool showBuffers = sample.gpuReclaimableMiB >= 0 && (sample.vramUsed < 0 || sample.vramTotal <= 0);
    setHidden(graphicsMemoryNote, !showBuffers);
    setHidden(vram.bar, showBuffers);
    if (!showBuffers) {
        setCapacity(vram, sample.vramUsed, sample.vramTotal);
        return;
    }

    if (lv_obj_get_style_text_font(vram.label, LV_PART_MAIN) != &pmn_readout) {
        lv_obj_set_style_text_font(vram.label, &pmn_readout, 0);
        lv_obj_set_height(vram.label, lv_font_get_line_height(&pmn_readout));
    }
    if (sample.gpuReclaimableMiB < 1024) formatted(vram.label, "%.0f MiB", sample.gpuReclaimableMiB);
    else formatted(vram.label, "%.1f GiB", sample.gpuReclaimableMiB / 1024);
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

void drawNoBattery(lv_event_t *event)
{
    auto *layer = lv_event_get_layer(event);
    lv_area_t bounds;
    lv_obj_get_coords(lv_event_get_target_obj(event), &bounds);
    const int x = bounds.x1;
    const int y = bounds.y1;

    lv_draw_rect_dsc_t battery;
    lv_draw_rect_dsc_init(&battery);
    battery.bg_opa = LV_OPA_TRANSP;
    battery.border_color = color(kMuted);
    battery.border_width = 2;
    battery.radius = 3;
    const lv_area_t body{x + 2, y + 8, x + 27, y + 22};
    lv_draw_rect(layer, &battery, &body);

    battery.bg_opa = LV_OPA_COVER;
    battery.bg_color = color(kMuted);
    battery.border_width = 0;
    battery.radius = 1;
    const lv_area_t terminal{x + 28, y + 12, x + 30, y + 18};
    lv_draw_rect(layer, &battery, &terminal);

    lv_draw_line_dsc_t slash;
    lv_draw_line_dsc_init(&slash);
    slash.p1 = {x + 5, y + 26};
    slash.p2 = {x + 28, y + 4};
    slash.round_start = slash.round_end = 1;
    slash.color = color(kBackground);
    slash.width = 5;
    lv_draw_line(layer, &slash);
    slash.color = color(kMuted);
    slash.width = 2;
    lv_draw_line(layer, &slash);
}

struct WeatherPainter {
    lv_layer_t *layer;
    lv_area_t bounds;

    void round(int x, int y, int width, int height, uint32_t ink) const
    {
        lv_draw_rect_dsc_t shape;
        lv_draw_rect_dsc_init(&shape);
        shape.radius = LV_RADIUS_CIRCLE;
        shape.bg_color = color(ink);
        lv_area_t area{bounds.x1 + x, bounds.y1 + y, bounds.x1 + x + width - 1, bounds.y1 + y + height - 1};
        lv_draw_rect(layer, &shape, &area);
    }

    void circle(int x, int y, int radius, uint32_t ink) const
    {
        round(x - radius, y - radius, 2 * radius, 2 * radius, ink);
    }

    void line(int x1, int y1, int x2, int y2, int width, uint32_t ink) const
    {
        lv_draw_line_dsc_t shape;
        lv_draw_line_dsc_init(&shape);
        shape.color = color(ink);
        shape.width = width;
        shape.round_start = shape.round_end = 1;
        shape.p1 = {bounds.x1 + x1, bounds.y1 + y1};
        shape.p2 = {bounds.x1 + x2, bounds.y1 + y2};
        lv_draw_line(layer, &shape);
    }

    void sun(int x, int y) const
    {
        circle(x, y, 20, kSun);
        constexpr int rays[][4] = {{0,-29,0,-36}, {20,-20,26,-26}, {29,0,36,0}, {20,20,26,26},
                                   {0,29,0,36}, {-20,20,-26,26}, {-29,0,-36,0}, {-20,-20,-26,-26}};
        for (const auto &ray : rays) line(x + ray[0], y + ray[1], x + ray[2], y + ray[3], 5, kSun);
    }

    void moon(int x, int y) const
    {
        circle(x, y, 25, kCloud);
        circle(x + 13, y - 10, 23, kWeatherPanel);
    }

    void cloud(int x, int y) const
    {
        round(x, y, 86, 33, kCloud);
        circle(x + 36, y + 4, 23, kCloud);
        circle(x + 63, y + 10, 16, kCloud);
    }
};

void drawWeatherIcon(lv_event_t *event)
{
    WeatherPainter icon{lv_event_get_layer(event), {}};
    lv_obj_get_coords(lv_event_get_target_obj(event), &icon.bounds);
    switch (displayedWeatherIcon) {
    case WeatherIcon::Sun: icon.sun(70, 47); break;
    case WeatherIcon::Moon: icon.moon(70, 47); break;
    case WeatherIcon::PartlyCloudy:
        icon.sun(92, 40);
        icon.cloud(20, 52);
        break;
    case WeatherIcon::PartlyCloudyNight:
        icon.moon(91, 33);
        icon.cloud(20, 52);
        break;
    case WeatherIcon::Cloud: icon.cloud(27, 38); break;
    case WeatherIcon::Fog:
        icon.cloud(27, 30);
        icon.line(23, 73, 113, 73, 4, kMuted);
        icon.line(36, 84, 105, 84, 4, kMuted);
        break;
    case WeatherIcon::Rain:
        icon.cloud(27, 28);
        for (int x : {49, 71, 93}) icon.line(x + 5, 68, x - 3, 86, 5, kCyan);
        break;
    case WeatherIcon::Snow:
        icon.cloud(27, 28);
        for (int x : {49, 71, 93}) {
            icon.line(x - 5, 78, x + 5, 78, 3, kText);
            icon.line(x - 3, 74, x + 3, 82, 3, kText);
            icon.line(x + 3, 74, x - 3, 82, 3, kText);
        }
        break;
    case WeatherIcon::Storm:
        icon.cloud(27, 25);
        icon.line(76, 62, 64, 77, 5, kSun);
        icon.line(64, 77, 77, 76, 5, kSun);
        icon.line(77, 76, 68, 91, 5, kSun);
        break;
    case WeatherIcon::None: break;
    }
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
    constexpr int markGap = 14;
    const int brandX = (266 - kPmnMarkWidth - markGap - textWidth("PMN", &pmn_wordmark)) / 2;
    lv_obj_set_pos(mark, brandX, 4);
    label(screen, brandX + kPmnMarkWidth + markGap, (58 - lv_font_get_line_height(&pmn_wordmark)) / 2, "PMN", &pmn_wordmark);
    flat(screen, 266, 9, 1, 40, kOutline);
    clockLabel = label(screen, 303, 6, "--:--", &pmn_clock, kText, 194, LV_TEXT_ALIGN_CENTER);
    addressLabel = label(screen, 303, 32, "--", &pmn_readout, kMuted, 194, LV_TEXT_ALIGN_CENTER);
    flat(screen, 533, 9, 1, 40, kOutline);
    statusLabel = label(screen, 609, 20, "OFFLINE", &pmn_heading, kRed, 114, LV_TEXT_ALIGN_CENTER);
    batteryIconLabel = label(screen, 662, 15, "", &lv_font_montserrat_24, kCyan);
    batteryPercentLabel = label(screen, 692, 20, "", &pmn_readout, kText, 64, LV_TEXT_ALIGN_CENTER);
    noBatteryIndicator = flat(screen, 700, 14, 33, 31, kBackground);
    lv_obj_add_event_cb(noBatteryIndicator, drawNoBattery, LV_EVENT_DRAW_MAIN_END, nullptr);
    setHidden(noBatteryIndicator, true);
    acLabel = label(screen, 756, 15, LV_SYMBOL_CHARGE, &lv_font_montserrat_24, kRed);
    setHidden(acLabel, true);
    flat(screen, 8, 58, 784, 1, kOutline);
    flat(screen, 8, 58, 49, 1, kRed);
    flat(screen, 743, 58, 49, 1, kCyan);

    auto *performance = panel(screen, 8, 70, 500, 230, kPerformancePanel, kRed, 2);
    label(performance, 16, 12, "PERFORMANCE", &pmn_heading, kRed);
    cpu = addProcessor(performance, 41, "CPU", kRed);
    flat(performance, 14, 124, 472, 1, kOutline);
    gpu = addProcessor(performance, 135, "GPU", kCyan);

    auto *weather = panel(screen, 518, 70, 274, 230, kWeatherPanel, kCyan, 2);
    label(weather, 16, 12, "WEATHER", &pmn_heading, kCyan);
    label(weather, 119, 10, "Open-Meteo", &pmn_body, kMuted, 136, LV_TEXT_ALIGN_RIGHT);
    weatherIconObject = flat(weather, 66, 36, 142, 99, kWeatherPanel);
    lv_obj_add_event_cb(weatherIconObject, drawWeatherIcon, LV_EVENT_DRAW_MAIN_END, nullptr);
    weatherTemperature = label(weather, 10, 144, "", &pmn_temperature, kText, 254, LV_TEXT_ALIGN_CENTER);
    weatherCity = label(weather, 10, 197, "", &pmn_body, kText, 254, LV_TEXT_ALIGN_CENTER);
    weatherStatus = label(weather, 12, 109, "Set city in Weather", &pmn_body, kMuted, 250, LV_TEXT_ALIGN_CENTER);
    ram = addCapacity(tile(screen, 8, "RAM", kRed), kRed);
    auto *graphicsMemory = tile(screen, 206, "VRAM", kCyan);
    vram = addCapacity(graphicsMemory, kCyan);
    graphicsMemoryNote = label(graphicsMemory, 12, 83, "Shared · reclaimable", &pmn_compact, kMuted, kTileTextWidth);
    setHidden(graphicsMemoryNote, true);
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
}

void showSetup(const char *networkName, const char *password, const char *address)
{
    formatted(setupHelp, "Join %s\nPassword: %s\nOpen the address above in your browser.", networkName, password);
    setText(addressLabel, address);
    setHidden(setupCard, false);
    setText(statusLabel, "SETUP");
    lv_obj_set_x(statusLabel, 609);
    setHidden(noBatteryIndicator, true);
    lv_obj_set_style_text_color(statusLabel, color(kCyan), 0);
}

bool dashboardClockDue(uint64_t nowMs)
{
    return dashboardClock.minute(nowMs) != displayedMinute;
}

void updateDashboardWeather(const WeatherView &weather)
{
    if (displayedWeatherIcon != weather.icon) {
        displayedWeatherIcon = weather.icon;
        lv_obj_invalidate(weatherIconObject);
    }
    if (weather.icon != WeatherIcon::None) formatted(weatherTemperature, "%d°C", static_cast<int>(std::lround(weather.temperature)));
    else setText(weatherTemperature, "");
    setText(weatherCity, weather.place.name);

    switch (weather.state) {
    case WeatherState::Unconfigured: setText(weatherStatus, "Set city in Weather"); break;
    case WeatherState::Waiting: setText(weatherStatus, "Waiting for weather"); break;
    case WeatherState::Unavailable: setText(weatherStatus, "Weather unavailable"); break;
    case WeatherState::Stale: setText(weatherStatus, "Last known"); break;
    case WeatherState::Ready: setText(weatherStatus, ""); break;
    }
    const bool stale = weather.state == WeatherState::Stale;
    lv_obj_set_y(weatherStatus, stale ? 126 : 109);
    lv_obj_set_y(weatherTemperature, stale ? 153 : 144);
    lv_obj_set_y(weatherCity, stale ? 203 : 197);
}

void updateDashboardClock(uint64_t nowMs)
{
    const int minute = dashboardClock.minute(nowMs);
    if (minute == displayedMinute) return;
    displayedMinute = minute;
    if (minute < 0) setText(clockLabel, "--:--");
    else formatted(clockLabel, "%02d:%02d", minute / 60, minute % 60);
}

void updateDashboard(unsigned id, const Sample *sample, bool online, const char *address, bool fresh, uint64_t nowMs)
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
    setText(addressLabel, address && *address ? address : "--");
    setText(statusLabel, online ? "ONLINE" : "OFFLINE");
    const bool batteryReported = data.hasBattery || data.battery >= 0;
    const bool noBattery = online && !batteryReported;
    lv_obj_set_x(statusLabel, batteryReported ? 544 : noBattery ? 586 : 609);
    const auto statusColor = color(online ? kCyan : kRed);
    if (!lv_color_eq(lv_obj_get_style_text_color(statusLabel, LV_PART_MAIN), statusColor)) {
        lv_obj_set_style_text_color(statusLabel, statusColor, 0);
    }

    updateDashboardClock(nowMs);
    if (batteryReported) {
        setText(batteryIconLabel, batteryIcon(data.battery));
        if (data.battery >= 0) formatted(batteryPercentLabel, "%.0f%%", data.battery);
        else setText(batteryPercentLabel, "--%");
    } else {
        setText(batteryIconLabel, "");
        setText(batteryPercentLabel, "");
    }
    setHidden(noBatteryIndicator, !noBattery);
    setHidden(acLabel, !data.onAc);

    setProcessor(cpu, data.cpu, data.cpuLoad, data.cpuTemp, fresh);
    setProcessor(gpu, data.gpu, data.gpuLoad, data.gpuTemp, fresh);
    setCapacity(ram, data.ramUsed, data.ramTotal);
    setGraphicsMemory(data);
    setCapacity(disk, data.diskUsed, data.diskTotal, storageCapacity);
    setRate(downloadLabel, data.download);
    setRate(uploadLabel, data.upload);
}

} // namespace pc_stats

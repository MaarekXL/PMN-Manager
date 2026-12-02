#include "weather_service.h"

#include <Arduino.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <esp_crt_bundle.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <freertos/task.h>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <memory>

namespace pc_stats {
namespace {

constexpr char kPlaceKey[] = "weather_place";
constexpr uint32_t kPlaceVersion = 1;
constexpr uint32_t kRefreshMs = 30 * 60 * 1000;
constexpr uint32_t kRetryMs = 5 * 60 * 1000;
constexpr uint32_t kSearchTimeoutMs = 20 * 1000;
constexpr size_t kMaxResponseBytes = 8192;

struct SavedPlace {
    uint32_t version = kPlaceVersion;
    WeatherPlace place;
};

enum class Request { Search, Forecast };

struct Job {
    Request type = Request::Forecast;
    uint32_t revision = 0;
    char query[WeatherService::kMaxQueryBytes + 1] = {};
    float latitude = 0;
    float longitude = 0;
};

struct Result {
    Request type = Request::Forecast;
    uint32_t revision = 0;
    bool ok = false;
    unsigned placeCount = 0;
    WeatherPlace places[WeatherService::kSearchLimit];
    WeatherIcon icon = WeatherIcon::None;
    float temperature = 0;
};

struct ResponseBody {
    char *data;
    size_t size = 0;
    bool overflow = false;
};

bool validPlace(const WeatherPlace &place)
{
    return place.name[0] && std::memchr(place.name, 0, sizeof(place.name)) &&
           std::memchr(place.region, 0, sizeof(place.region)) && std::memchr(place.country, 0, sizeof(place.country)) &&
           std::isfinite(place.latitude) && std::abs(place.latitude) <= 90 &&
           std::isfinite(place.longitude) && std::abs(place.longitude) <= 180;
}

template <size_t Size>
void copyUtf8(char (&dest)[Size], const char *source)
{
    size_t length = strnlen(source, Size);
    if (length == Size) {
        --length;
        while (length && (static_cast<unsigned char>(source[length]) & 0xC0) == 0x80) --length;
    }
    std::memcpy(dest, source, length);
    dest[length] = '\0';
}

void encodeQuery(const char *query, char *out)
{
    constexpr char hex[] = "0123456789ABCDEF";
    for (const auto *ch = reinterpret_cast<const unsigned char *>(query); *ch; ++ch) {
        if ((*ch >= 'A' && *ch <= 'Z') || (*ch >= 'a' && *ch <= 'z') || (*ch >= '0' && *ch <= '9') ||
            *ch == '-' || *ch == '_' || *ch == '.' || *ch == '~') {
            *out++ = *ch;
        } else {
            *out++ = '%';
            *out++ = hex[*ch >> 4];
            *out++ = hex[*ch & 15];
        }
    }
    *out = '\0';
}

esp_err_t onHttpEvent(esp_http_client_event_t *event)
{
    if (event->event_id != HTTP_EVENT_ON_DATA || event->data_len <= 0) return ESP_OK;
    auto &body = *static_cast<ResponseBody *>(event->user_data);
    const size_t length = event->data_len;
    if (body.overflow || length > kMaxResponseBytes - body.size) {
        body.overflow = true;
        return ESP_FAIL;
    }
    std::memcpy(body.data + body.size, event->data, length);
    body.size += length;
    return ESP_OK;
}

bool fetchJson(const char *url, JsonDocument &json)
{
    std::unique_ptr<char, decltype(&std::free)> buffer(
        static_cast<char *>(heap_caps_malloc(kMaxResponseBytes + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)), &std::free);
    if (!buffer) return false;
    ResponseBody body{buffer.get()};
    esp_http_client_config_t config{};
    config.url = url;
    config.crt_bundle_attach = esp_crt_bundle_attach;
    config.timeout_ms = 4500;
    config.disable_auto_redirect = true;
    config.event_handler = onHttpEvent;
    config.user_data = &body;
    const auto client = esp_http_client_init(&config);
    if (!client) return false;
    const bool ok = esp_http_client_perform(client) == ESP_OK && esp_http_client_get_status_code(client) == 200 &&
                    esp_http_client_is_complete_data_received(client) && !body.overflow;
    esp_http_client_cleanup(client);
    if (!ok) return false;
    body.data[body.size] = '\0';
    return !deserializeJson(json, body.data, body.size) && json.is<JsonObject>();
}

bool searchPlaces(const Job &job, Result &result)
{
    char encoded[WeatherService::kMaxQueryBytes * 3 + 1];
    encodeQuery(job.query, encoded);
    char url[330];
    snprintf(url, sizeof(url), "https://geocoding-api.open-meteo.com/v1/search?name=%s&count=%u&language=en",
             encoded, WeatherService::kSearchLimit);
    JsonDocument json;
    if (!fetchJson(url, json)) return false;
    for (JsonObjectConst item : json["results"].as<JsonArrayConst>()) {
        if (result.placeCount >= WeatherService::kSearchLimit) break;
        if (!item["latitude"].is<float>() || !item["longitude"].is<float>()) continue;
        WeatherPlace place;
        copyUtf8(place.name, item["name"] | "");
        copyUtf8(place.region, item["admin1"] | "");
        copyUtf8(place.country, item["country"] | "");
        place.latitude = item["latitude"].as<float>();
        place.longitude = item["longitude"].as<float>();
        if (validPlace(place)) result.places[result.placeCount++] = place;
    }
    return true;
}

bool fetchForecast(const Job &job, Result &result)
{
    char url[220];
    snprintf(url, sizeof(url),
             "https://api.open-meteo.com/v1/meteofrance?latitude=%.5f&longitude=%.5f&current=temperature_2m,weather_code,is_day",
             job.latitude, job.longitude);
    JsonDocument json;
    if (!fetchJson(url, json)) return false;
    const JsonObjectConst current = json["current"];
    if (!current["temperature_2m"].is<float>() || !current["weather_code"].is<int>() ||
        !current["is_day"].is<int>()) return false;
    const float temperature = current["temperature_2m"];
    const auto icon = weatherIcon(current["weather_code"], current["is_day"].as<int>() != 0);
    if (!std::isfinite(temperature) || temperature < -100 || temperature > 80 || icon == WeatherIcon::None) return false;
    result.temperature = temperature;
    result.icon = icon;
    return true;
}

bool reached(uint32_t now, uint32_t deadline)
{
    return static_cast<int32_t>(now - deadline) >= 0;
}

} // namespace

void WeatherService::load()
{
    Preferences prefs;
    SavedPlace record;
    if (prefs.begin("pc_stats", true) && prefs.getBytesLength(kPlaceKey) == sizeof(record) &&
        prefs.getBytes(kPlaceKey, &record, sizeof(record)) == sizeof(record) &&
        record.version == kPlaceVersion && validPlace(record.place)) setPlace(record.place);
}

void WeatherService::setPlace(const WeatherPlace &place)
{
    ++placeRevision_;
    view_ = WeatherView{place, place.name[0] ? WeatherState::Waiting : WeatherState::Unconfigured};
    forecastScheduled_ = false;
    changed_ = true;
}

bool WeatherService::search(const char *query)
{
    if (!query) return false;
    const size_t length = std::strlen(query);
    if (!connected_ || length < 2 || length > kMaxQueryBytes) return false;
    ++searchId_;
    std::memcpy(query_, query, length + 1);
    placeCount_ = 0;
    searchDeadline_ = millis() + kSearchTimeoutMs;
    searchPending_ = true;
    searchState_ = SearchState::Working;
    return true;
}

bool WeatherService::select(unsigned index, uint32_t searchId)
{
    if (searchState_ != SearchState::Done || searchId != searchId_ || index >= placeCount_) return false;
    const SavedPlace record{kPlaceVersion, places_[index]};
    Preferences prefs;
    if (!prefs.begin("pc_stats", false) || prefs.putBytes(kPlaceKey, &record, sizeof(record)) != sizeof(record)) return false;
    setPlace(record.place);
    return true;
}

bool WeatherService::clear()
{
    Preferences prefs;
    if (!prefs.begin("pc_stats", false) || (prefs.isKey(kPlaceKey) && !prefs.remove(kPlaceKey))) return false;
    setPlace(WeatherPlace{});
    return true;
}

bool WeatherService::startWorker()
{
    if (jobs_) return true;
    jobs_ = xQueueCreate(1, sizeof(Job));
    results_ = xQueueCreate(1, sizeof(Result));
    if (jobs_ && results_ && xTaskCreate(worker, "weather", 8192, this, 1, nullptr) == pdPASS) return true;
    if (jobs_) vQueueDelete(jobs_);
    if (results_) vQueueDelete(results_);
    jobs_ = results_ = nullptr;
    return false;
}

void WeatherService::worker(void *context)
{
    auto &service = *static_cast<WeatherService *>(context);
    Job job;
    for (;;) {
        if (xQueueReceive(service.jobs_, &job, portMAX_DELAY) != pdTRUE) continue;
        Result result;
        result.type = job.type;
        result.revision = job.revision;
        result.ok = job.type == Request::Search ? searchPlaces(job, result) : fetchForecast(job, result);
        xQueueSend(service.results_, &result, portMAX_DELAY);
    }
}

bool WeatherService::clockReady(uint32_t now)
{
    if (std::time(nullptr) >= 1'700'000'000) return true;
    if (!clockRequested_) {
        configTime(0, 0, "pool.ntp.org");
        clockRequested_ = true;
        clockDeadline_ = now + kSearchTimeoutMs;
    } else if (view_.state == WeatherState::Waiting && reached(now, clockDeadline_)) {
        view_.state = WeatherState::Unavailable;
        changed_ = true;
    }
    return false;
}

bool WeatherService::poll(uint32_t now, bool connected)
{
    if (connected != connected_) {
        connected_ = connected;
        if (!connected) clockRequested_ = false;
        if (view_.place.name[0]) {
            forecastScheduled_ = false;
            if (!connected) view_.state = view_.icon == WeatherIcon::None ? WeatherState::Unavailable : WeatherState::Stale;
            else if (view_.icon == WeatherIcon::None) view_.state = WeatherState::Waiting;
            changed_ = true;
        }
    }
    Result result;
    if (busy_ && xQueueReceive(results_, &result, 0) == pdTRUE) {
        busy_ = false;
        if (result.type == Request::Search) {
            if (result.revision == searchId_ && searchState_ == SearchState::Working) {
                searchState_ = result.ok ? SearchState::Done : SearchState::Failed;
                placeCount_ = result.placeCount;
                for (unsigned index = 0; index < placeCount_; ++index) places_[index] = result.places[index];
            }
        } else if (result.revision == placeRevision_) {
            if (result.ok) {
                view_.temperature = result.temperature;
                view_.icon = result.icon;
            }
            view_.state = result.ok && connected ? WeatherState::Ready :
                          view_.icon == WeatherIcon::None ? WeatherState::Unavailable : WeatherState::Stale;
            nextForecast_ = now + (result.ok ? kRefreshMs : kRetryMs);
            forecastScheduled_ = connected;
            changed_ = true;
        }
    }
    if (searchState_ == SearchState::Working && (!connected || reached(now, searchDeadline_))) {
        searchPending_ = false;
        searchState_ = SearchState::Failed;
    }

    const bool forecastDue = view_.place.name[0] && (!forecastScheduled_ || reached(now, nextForecast_));
    if (!busy_ && connected && (searchPending_ || forecastDue) && clockReady(now)) {
        Job job;
        if (searchPending_) {
            job.type = Request::Search;
            job.revision = searchId_;
            std::memcpy(job.query, query_, sizeof(query_));
            searchPending_ = false;
        } else {
            job.revision = placeRevision_;
            job.latitude = view_.place.latitude;
            job.longitude = view_.place.longitude;
        }
        busy_ = startWorker() && xQueueSend(jobs_, &job, 0) == pdTRUE;
        if (!busy_ && job.type == Request::Search) searchState_ = SearchState::Failed;
        if (!busy_ && job.type == Request::Forecast) {
            view_.state = view_.icon == WeatherIcon::None ? WeatherState::Unavailable : WeatherState::Stale;
            nextForecast_ = now + kRetryMs;
            forecastScheduled_ = true;
            changed_ = true;
        }
    }
    const bool changed = changed_;
    changed_ = false;
    return changed;
}

} // namespace pc_stats

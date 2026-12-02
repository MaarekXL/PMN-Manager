#pragma once

#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

#include "weather_data.h"

namespace pc_stats {

class WeatherService {
public:
    static constexpr unsigned kSearchLimit = 5;
    static constexpr unsigned kMaxQueryBytes = 72;
    enum class SearchState : uint8_t { Idle, Working, Done, Failed };

    void load();
    bool poll(uint32_t now, bool connected);
    bool search(const char *query);
    bool select(unsigned index, uint32_t searchId);
    bool clear();

    const WeatherView &view() const { return view_; }
    SearchState searchState() const { return searchState_; }
    const char *query() const { return query_; }
    unsigned placeCount() const { return placeCount_; }
    uint32_t searchId() const { return searchId_; }
    const WeatherPlace &place(unsigned index) const { return places_[index]; }

private:
    static void worker(void *context);
    bool startWorker();
    bool clockReady(uint32_t now);
    void setPlace(const WeatherPlace &place);

    QueueHandle_t jobs_ = nullptr;
    QueueHandle_t results_ = nullptr;
    WeatherView view_;
    WeatherPlace places_[kSearchLimit];
    char query_[kMaxQueryBytes + 1] = {};
    unsigned placeCount_ = 0;
    uint32_t searchId_ = 0;
    uint32_t searchDeadline_ = 0;
    uint32_t placeRevision_ = 0;
    uint32_t nextForecast_ = 0;
    uint32_t clockDeadline_ = 0;
    SearchState searchState_ = SearchState::Idle;
    bool forecastScheduled_ = false;
    bool searchPending_ = false;
    bool busy_ = false;
    bool connected_ = false;
    bool clockRequested_ = false;
    bool changed_ = true;
};

} // namespace pc_stats

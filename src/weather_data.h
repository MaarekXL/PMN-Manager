#pragma once

#include <cstdint>

namespace pc_stats {

enum class WeatherIcon : uint8_t { None, Sun, Moon, PartlyCloudy, PartlyCloudyNight, Cloud, Fog, Rain, Snow, Storm };

constexpr WeatherIcon weatherIcon(int code, bool day)
{
    switch (code) {
    case 0: case 1: return day ? WeatherIcon::Sun : WeatherIcon::Moon;
    case 2: return day ? WeatherIcon::PartlyCloudy : WeatherIcon::PartlyCloudyNight;
    case 3: return WeatherIcon::Cloud;
    case 45: case 48: return WeatherIcon::Fog;
    case 51: case 53: case 55: case 56: case 57: case 61: case 63: case 65:
    case 66: case 67: case 80: case 81: case 82: return WeatherIcon::Rain;
    case 71: case 73: case 75: case 77: case 85: case 86: return WeatherIcon::Snow;
    case 95: case 96: case 99: return WeatherIcon::Storm;
    default: return WeatherIcon::None;
    }
}

enum class WeatherState : uint8_t { Unconfigured, Waiting, Ready, Stale, Unavailable };

struct WeatherPlace {
    char name[64] = {};
    char region[64] = {};
    char country[48] = {};
    float latitude = 0;
    float longitude = 0;
};

struct WeatherView {
    WeatherPlace place;
    WeatherState state = WeatherState::Unconfigured;
    WeatherIcon icon = WeatherIcon::None;
    float temperature = 0;
};

} // namespace pc_stats

#pragma once

#include <cstdint>
#include <cstring>

namespace pc_stats {

class DashboardClock {
public:
    bool sync(const char *text, uint64_t nowMs)
    {
        const auto size = std::strlen(text);
        if ((size != 5 && size != 8) || text[2] != ':' || (size == 8 && text[5] != ':')) return false;
        const int hours = readPair(text);
        const int minutes = readPair(text + 3);
        const int seconds = size == 8 ? readPair(text + 6) : 0;
        if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59 || seconds < 0 || seconds > 59) return false;

        // A source supplying only hours and minutes still lets the clock advance between updates.
        if (size == 5 && minute(nowMs) == hours * 60 + minutes) return true;
        seconds_ = hours * 3600 + minutes * 60 + seconds;
        measuredAt_ = nowMs;
        return true;
    }

    int minute(uint64_t nowMs) const
    {
        if (seconds_ < 0) return -1;
        const uint64_t elapsed = nowMs >= measuredAt_ ? (nowMs - measuredAt_) / 1000 : 0;
        return static_cast<int>(((static_cast<uint64_t>(seconds_) + elapsed) / 60) % (24 * 60));
    }

private:
    static int readPair(const char *text)
    {
        if (text[0] < '0' || text[0] > '9' || text[1] < '0' || text[1] > '9') return -1;
        return (text[0] - '0') * 10 + text[1] - '0';
    }

    uint64_t measuredAt_ = 0;
    int seconds_ = -1;
};

} // namespace pc_stats

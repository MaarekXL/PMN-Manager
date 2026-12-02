#include "dashboard_clock.h"

#include <cassert>

int main()
{
    pc_stats::DashboardClock clock;
    assert(clock.minute(0) == -1);
    assert(!clock.sync("8:15", 0));
    assert(!clock.sync("24:00:00", 0));
    assert(!clock.sync("22:49:60", 0));
    assert(!clock.sync("22:4x", 0));
    assert(clock.minute(0) == -1);

    assert(clock.sync("22:49:42", 1000));
    assert(clock.minute(18'999) == 22 * 60 + 49);
    assert(clock.minute(19'000) == 22 * 60 + 50);
    assert(!clock.sync("no time", 19'000));
    assert(clock.minute(19'000) == 22 * 60 + 50);

    assert(clock.sync("23:59:58", 20'000));
    assert(clock.minute(21'999) == 23 * 60 + 59);
    assert(clock.minute(22'000) == 0);

    assert(clock.sync("08:07", 100'000));
    assert(clock.sync("08:07", 155'000));
    assert(clock.minute(160'000) == 8 * 60 + 8);
}

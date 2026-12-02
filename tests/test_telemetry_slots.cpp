#include "telemetry_slots.h"

#include <cassert>
#include <cstring>

using namespace pc_stats;

int main()
{
    TelemetrySlots slots;
    assert(slots.legacy(0, 10, 0));
    assert(!slots.legacy(0, 20, 1));
    assert(slots.conflict(0, 1) == 20);
    assert(slots.legacy(0, 10, 2));
    assert(std::strcmp(slots.managed(0, "client-a", 1, 10, 3).status, "busy") == 0);
    assert(slots.managed(kAutoPcId, "client-a", 1, 10, 4).id == 1);
    assert(slots.reserved(1, 4));
    assert(!slots.legacy(1, 10, 5));
    assert(slots.managed(kAutoPcId, "client-b", 1, 20, 5).id == 2);
    assert(std::strcmp(slots.managed(kAutoPcId, "client-a", 1, 10, 6).status, "stale") == 0);
    assert(slots.managed(kAutoPcId, "client-a", 2, 11, 6).id == 1);
    assert(slots.managed(4, "client-a", 3, 11, 7).id == 4);
    assert(!slots.active(1, 7));
    assert(slots.managed(0, "client-c", 4, 30, kTimeoutMs + 2).id == 0);
    assert(!slots.active(2, 2 * kTimeoutMs));

    TelemetrySlots full;
    for (unsigned id = 0; id < kHostCount; ++id) assert(full.legacy(id, 10, 0xfffffff0));
    assert(full.occupied(5) == 0xffff);
    assert(std::strcmp(full.managed(kAutoPcId, "client-a", 5, 10, 6).status, "full") == 0);
    assert(full.occupied(kTimeoutMs) == 0);
    full.expire(kTimeoutMs);
    assert(full.occupied(5) == 0);
    assert(full.managed(kAutoPcId, "client-a", 6, 10, kTimeoutMs).id == 1);

    TelemetrySlots pool;
    for (unsigned id = 1; id <= 7; ++id) assert(pool.legacy(id, 10, 0));
    assert(pool.occupied(1) == 0x00fe);
    assert(std::strcmp(pool.managed(kAutoPcId, "client-a", 1, 10, 1).status, "full") == 0);
    assert(pool.legacy(0, 20, 1));
    assert(pool.managed(8, "client-a", 2, 10, 1).id == 8);
    assert(!pool.preferencesDirty());

    TelemetrySlots beforeRestart;
    assert(beforeRestart.managed(kAutoPcId, "client-a", 1, 10, 1).id == 1);
    assert(beforeRestart.managed(kAutoPcId, "client-b", 1, 20, 1).id == 2);
    assert(beforeRestart.preferencesDirty());
    beforeRestart.preferencesSaved();
    assert(beforeRestart.managed(kAutoPcId, "client-a", 2, 10, 2).id == 1);
    assert(!beforeRestart.preferencesDirty());
    const auto saved = beforeRestart.automaticOwners();

    TelemetrySlots restarted;
    restarted.restoreAutomaticOwners(saved);
    assert(restarted.managed(kAutoPcId, "client-b", 1, 20, 1).id == 2);
    assert(restarted.managed(kAutoPcId, "client-a", 1, 10, 1).id == 1);
    assert(!restarted.preferencesDirty());

    TelemetrySlots conflictAfterRestart;
    conflictAfterRestart.restoreAutomaticOwners(saved);
    assert(conflictAfterRestart.legacy(1, 40, 0));
    assert(conflictAfterRestart.managed(kAutoPcId, "client-a", 1, 10, 1).id == 3);
    assert(conflictAfterRestart.preferencesDirty());
    assert(conflictAfterRestart.automaticOwners()[0][0] == '\0');
    assert(conflictAfterRestart.managed(kAutoPcId, "client-b", 1, 20, 2).id == 2);

    TelemetrySlots newcomer;
    newcomer.restoreAutomaticOwners(saved);
    assert(newcomer.managed(kAutoPcId, "client-c", 1, 30, 1).id == 3);
    assert(newcomer.managed(13, "client-d", 1, 40, 1).id == 13);
    assert(newcomer.managed(kAutoPcId, "client-d", 2, 40, 2).id == 4);
    assert(!newcomer.active(13, 2));
}

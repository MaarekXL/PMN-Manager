#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

#include "pc_stats.h"

namespace pc_stats {

constexpr unsigned kAutoPcId = 255;
constexpr unsigned kFirstAutomaticId = 1;
constexpr unsigned kLastAutomaticId = 7;
constexpr unsigned kAutomaticSlotCount = kLastAutomaticId - kFirstAutomaticId + 1;

using AutomaticOwners = std::array<std::array<char, 33>, kAutomaticSlotCount>;

constexpr bool isAutomaticId(unsigned id)
{
    return id >= kFirstAutomaticId && id <= kLastAutomaticId;
}

struct SlotClaim {
    const char *status;
    int id;
};

class TelemetrySlots {
public:
    const AutomaticOwners &automaticOwners() const { return automaticOwners_; }
    bool preferencesDirty() const { return preferencesDirty_; }
    void preferencesSaved() { preferencesDirty_ = false; }
    void restoreAutomaticOwners(const AutomaticOwners &owners) { automaticOwners_ = owners; }

    void expire(uint32_t now)
    {
        for (unsigned id = 0; id < kHostCount; ++id) {
            if (slots_[id].occupied && !active(id, now)) slots_[id] = {};
        }
    }

    bool active(unsigned id, uint32_t now) const
    {
        const auto &slot = slots_[id];
        return slot.occupied && now - slot.at < kTimeoutMs;
    }

    bool reserved(unsigned id, uint32_t now) const
    {
        return active(id, now) && slots_[id].client[0];
    }

    uint32_t conflict(unsigned id, uint32_t now) const
    {
        const auto &slot = slots_[id];
        return active(id, now) && now - slot.conflictAt < kTimeoutMs ? slot.conflictIp : 0;
    }

    uint16_t occupied(uint32_t now) const
    {
        uint16_t mask = 0;
        for (unsigned id = 0; id < kHostCount; ++id) {
            if (active(id, now)) mask |= 1U << id;
        }
        return mask;
    }

    bool legacy(unsigned id, uint32_t ip, uint32_t now)
    {
        auto &slot = slots_[id];
        if (active(id, now)) {
            if (slot.client[0] || slot.ip != ip) {
                recordConflict(slot, ip, now);
                return false;
            }
            slot.at = now;
            return true;
        }
        slot = {};
        slot.ip = ip;
        slot.at = now;
        slot.occupied = true;
        return true;
    }

    SlotClaim managed(unsigned wanted, const char *client, uint64_t stamp, uint32_t ip, uint32_t now)
    {
        unsigned current = kAutoPcId;
        for (unsigned id = 0; id < kHostCount; ++id) {
            if (active(id, now) && std::strcmp(slots_[id].client, client) == 0) {
                current = id;
                break;
            }
        }
        if (current != kAutoPcId && stamp <= slots_[current].stamp) return {"stale", -1};
        const unsigned id = wanted == kAutoPcId ? (isAutomaticId(current) ? current : availableAutomaticId(client, now)) : wanted;
        if (id == kAutoPcId) return {"full", -1};
        auto &slot = slots_[id];
        if (id != current && active(id, now)) {
            recordConflict(slot, ip, now);
            return {"busy", -1};
        }
        if (id != current) {
            slot = {};
            std::strcpy(slot.client, client);
            if (current != kAutoPcId) slots_[current] = {};
        }
        slot.ip = ip;
        slot.at = now;
        slot.stamp = stamp;
        slot.occupied = true;
        if (wanted == kAutoPcId) rememberAutomaticId(id, client);
        return {"ok", static_cast<int>(id)};
    }

private:
    struct Slot {
        char client[33] = {};
        uint64_t stamp = 0;
        uint32_t ip = 0;
        uint32_t at = 0;
        uint32_t conflictIp = 0;
        uint32_t conflictAt = 0;
        bool occupied = false;
    };

    static void recordConflict(Slot &slot, uint32_t ip, uint32_t now)
    {
        slot.conflictIp = ip;
        slot.conflictAt = now;
    }

    unsigned availableAutomaticId(const char *client, uint32_t now) const
    {
        unsigned firstFree = kAutoPcId;
        unsigned unremembered = kAutoPcId;
        for (unsigned id = kFirstAutomaticId; id <= kLastAutomaticId; ++id) {
            if (active(id, now)) continue;
            const auto &owner = automaticOwners_[id - kFirstAutomaticId];
            if (std::strcmp(owner.data(), client) == 0) return id;
            if (firstFree == kAutoPcId) firstFree = id;
            if (unremembered == kAutoPcId && !owner[0]) unremembered = id;
        }
        return unremembered == kAutoPcId ? firstFree : unremembered;
    }

    void rememberAutomaticId(unsigned id, const char *client)
    {
        auto &owner = automaticOwners_[id - kFirstAutomaticId];
        if (std::strcmp(owner.data(), client) == 0) return;
        for (auto &previous : automaticOwners_) {
            if (std::strcmp(previous.data(), client) == 0) previous = {};
        }
        std::strcpy(owner.data(), client);
        preferencesDirty_ = true;
    }

    Slot slots_[kHostCount]{};
    AutomaticOwners automaticOwners_{};
    bool preferencesDirty_ = false;
};

} // namespace pc_stats

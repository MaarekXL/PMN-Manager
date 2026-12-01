#pragma once

#include <cstdint>

struct DisplayHardwareConfig {
    unsigned rgbBounceLines = 10;
    uint32_t rgbPixelClockHz = 0;
    bool rgbDirectMode = false;
};

void initDisplayHardware(const DisplayHardwareConfig &config = {});

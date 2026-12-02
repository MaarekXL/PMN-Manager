#pragma once

#include <Arduino.h>

namespace pc_stats {

class TelemetryAuth {
public:
    void load();
    bool rotate();
    const char *key() const { return key_; }
    const char *boot() const { return boot_; }
    bool verify(const String &message, const char *signature) const;
    String sign(const String &message) const;

    static bool isHex(const char *text, size_t length);

private:
    char key_[33]{};
    char boot_[33]{};
};

} // namespace pc_stats

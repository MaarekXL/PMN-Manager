#include "telemetry_auth.h"

#include <Preferences.h>
#include <esp_random.h>
#include <mbedtls/md.h>

#include <cstring>

namespace pc_stats {
namespace {

void hexEncode(const uint8_t *bytes, size_t size, char *out)
{
    constexpr char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < size; ++i) {
        out[i * 2] = digits[bytes[i] >> 4];
        out[i * 2 + 1] = digits[bytes[i] & 15];
    }
    out[size * 2] = '\0';
}

void randomHex(char (&out)[33])
{
    uint8_t bytes[16];
    esp_fill_random(bytes, sizeof(bytes));
    hexEncode(bytes, sizeof(bytes), out);
}

} // namespace

bool TelemetryAuth::isHex(const char *text, size_t length)
{
    if (!text || std::strlen(text) != length) return false;
    for (size_t i = 0; i < length; ++i) {
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return false;
    }
    return true;
}

void TelemetryAuth::load()
{
    randomHex(boot_);
    key_[0] = '\0';
    Preferences settings;
    if (settings.begin("pc_stats", true) && settings.getString("telemetry_key", key_, sizeof(key_)) &&
        !isHex(key_, 32)) key_[0] = '\0';
}

bool TelemetryAuth::rotate()
{
    char next[33];
    randomHex(next);
    Preferences settings;
    if (!settings.begin("pc_stats", false) || settings.putString("telemetry_key", next) != 32) return false;
    std::memcpy(key_, next, sizeof(key_));
    randomHex(boot_);
    return true;
}

String TelemetryAuth::sign(const String &message) const
{
    uint8_t digest[32];
    const auto *algorithm = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (!key_[0] || !algorithm ||
        mbedtls_md_hmac(algorithm, reinterpret_cast<const unsigned char *>(key_), 32,
                        reinterpret_cast<const unsigned char *>(message.c_str()), message.length(), digest) != 0) return {};
    char result[65];
    hexEncode(digest, sizeof(digest), result);
    return result;
}

bool TelemetryAuth::verify(const String &message, const char *signature) const
{
    if (!isHex(signature, 64)) return false;
    const String expected = sign(message);
    if (expected.length() != 64) return false;
    unsigned difference = 0;
    for (size_t i = 0; i < 64; ++i) difference |= expected[i] ^ signature[i];
    return difference == 0;
}

} // namespace pc_stats

#include "display_hardware.h"

#include <Arduino.h>
#include <esp_display_panel.hpp>
#include <esp_err.h>
#include <esp_heap_caps.h>

#include "esp_lv_adapter_arduino.h"

using namespace esp_panel::board;
using namespace esp_panel::drivers;

namespace {

// Temporary hardware diagnostic: keep the panel on the driver's native
// colour-bar test before LVGL or Wi-Fi are started. Set to false once the
// physical RGB panel path has been validated.
constexpr bool kPanelColorBarDiagnostic = false;

} // namespace

void initDisplayHardware(const DisplayHardwareConfig &config)
{
    Serial.println("Display: creating board");
    Board *board = new Board();
    if (board == nullptr || !board->init()) {
        Serial.println("Board init failed");
        while (true) {
            delay(1'000);
        }
    }
    Serial.printf("Display: board initialized, PSRAM=%u bytes, free=%u bytes\n",
        static_cast<unsigned>(ESP.getPsramSize()), static_cast<unsigned>(ESP.getFreePsram()));

    const auto rotation = ESP_LV_ADAPTER_ROTATE_0;
    const auto tearMode = ESP_LV_ADAPTER_TEAR_AVOID_MODE_DEFAULT_RGB;
    const uint8_t frameBufferCount = esp_lv_adapter_get_required_frame_buffer_count(tearMode, rotation);
    LCD *lcd = board->getLCD();
    if (lcd == nullptr) {
        Serial.println("LCD unavailable");
        while (true) {
            delay(1'000);
        }
    }
    auto *lcdBus = lcd->getBus();
    if (lcdBus->getBasicAttributes().type == ESP_PANEL_BUS_TYPE_RGB) {
        auto *rgbBus = static_cast<BusRGB *>(lcdBus);
        ESP_ERROR_CHECK(lcd->configFrameBufferNumber(frameBufferCount) ? ESP_OK : ESP_FAIL);
        if (config.rgbPixelClockHz) {
            ESP_ERROR_CHECK(rgbBus->configRGB_FreqHz(config.rgbPixelClockHz) ? ESP_OK : ESP_FAIL);
            Serial.printf("Display: RGB pixel clock requested at %lu Hz\n", static_cast<unsigned long>(config.rgbPixelClockHz));
        }
        const uint32_t dmaCaps = MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA;
        const size_t bytesPerBounceBuffer = lcd->getFrameWidth() * config.rgbBounceLines * sizeof(uint16_t);
        constexpr size_t dmaReserve = 64 * 1024;
        const bool roomForLargerBuffers = heap_caps_get_largest_free_block(dmaCaps) >= bytesPerBounceBuffer &&
                                          heap_caps_get_free_size(dmaCaps) >= 2 * bytesPerBounceBuffer + dmaReserve;
        const unsigned bounceLines = roomForLargerBuffers ? config.rgbBounceLines : 10;
        ESP_ERROR_CHECK(rgbBus->configRGB_BounceBufferSize(lcd->getFrameWidth() * bounceLines) ? ESP_OK : ESP_FAIL);
        Serial.printf("Display: RGB bounce buffers of %u lines\n", bounceLines);
    }
    if (!board->begin()) {
        Serial.println("Board begin failed");
        while (true) {
            delay(1'000);
        }
    }
    Serial.println("Display: panel and backlight started");

    if constexpr (kPanelColorBarDiagnostic) {
        const bool colorBarOk = lcd->colorBarTest();
        Serial.printf("Display: persistent color-bar diagnostic=%s\n", colorBarOk ? "OK" : "FAILED");
        while (true) {
            delay(1'000);
        }
    }

    esp_lv_adapter_config_t adapterConfig = ESP_LV_ADAPTER_DEFAULT_CONFIG();
    adapterConfig.task_stack_size = 12 * 1024;
    adapterConfig.task_priority = 2;
    adapterConfig.task_core_id = ARDUINO_RUNNING_CORE;
    ESP_ERROR_CHECK(esp_lv_adapter_init(&adapterConfig));

    esp_lv_adapter_display_config_t displayConfig = ESP_LV_ADAPTER_DISPLAY_RGB_DEFAULT_CONFIG(
        lcd,
        static_cast<uint16_t>(lcd->getFrameWidth()),
        static_cast<uint16_t>(lcd->getFrameHeight()),
        rotation
    );
    displayConfig.profile.use_psram = true;
    displayConfig.profile.rgb_direct_mode = config.rgbDirectMode;
    lv_display_t *display = esp_lv_adapter_register_display(&displayConfig);
    if (display == nullptr) {
        Serial.println("LVGL display registration failed");
        while (true) {
            delay(1'000);
        }
    }
    ESP_ERROR_CHECK(esp_lv_adapter_start());
    Serial.println("Display: LVGL adapter started");
}

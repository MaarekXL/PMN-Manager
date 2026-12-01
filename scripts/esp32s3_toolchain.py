from pathlib import Path

Import("env")

# Espressif's unified Xtensa toolchain needs the selected core profile during
# the final link as well as compilation so it picks the ESP32-S3 multilibs.
env.Append(LINKFLAGS=["-mdynconfig=xtensa_esp32s3.so"])

# pioarduino 55.03.311 strips every "-L" from CMake's library paths, including
# the one in this project's directory name. Supply those paths directly.
if "espidf" in env.get("PIOFRAMEWORK", []):
    components = Path(env.PioPlatform().get_package_dir("framework-espidf")) / "components"
    build = Path(env.subst("$BUILD_DIR"))
    speech = Path(env.subst("$PROJECT_DIR")) / "managed_components" / "espressif__esp-sr"
    library_paths = [
        components / "esp_rom/esp32s3/ld",
        components / "soc/esp32s3/ld",
        components / "esp_phy/lib/esp32s3",
        components / "esp_wifi/lib/esp32s3",
        build / "esp-idf/esp_system/ld",
        speech / "lib/esp32s3",
        speech / "esp-tts/esp_tts_chinese/esp32s3",
    ]
    env.Append(LINKFLAGS=[f"-L{path}" for path in library_paths])

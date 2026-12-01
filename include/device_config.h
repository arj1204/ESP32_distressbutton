#pragma once
#include <Arduino.h>

// Settings read from /config.txt in the ESP32's flash (LittleFS).
struct DeviceConfig {
  String userId;
  String userInfo;
  String location;
  String server;      // full alert URL, e.g. http://192.168.0.160:8000/api/alert
  String apiKey;      // sent with every alert; must match DEVICE_API_KEY in the server's .env
  bool   loaded = false;
};

// Reads /config.txt the first time it is called; later calls return the same data.
// If the file is missing, every field is empty and loaded is false.
const DeviceConfig& deviceConfig();
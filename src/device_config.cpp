#include "device_config.h"
#include <LittleFS.h>

static DeviceConfig cfg;
static bool tried = false;

// Handles one "key=value" line. Blank lines and lines starting with # are ignored.
static void parseLine(String line) {
  line.trim();
  if (line.length() == 0 || line[0] == '#') return;
  int eq = line.indexOf('=');
  if (eq < 1) return;

  String k = line.substring(0, eq);
  String v = line.substring(eq + 1);
  k.trim();
  v.trim();

  if      (k == "user_id")   cfg.userId   = v;
  else if (k == "user_info") cfg.userInfo = v;
  else if (k == "location")  cfg.location = v;
  else if (k == "server")    cfg.server   = v;
  else if (k == "api_key")   cfg.apiKey   = v;
}

const DeviceConfig& deviceConfig() {
  if (tried) return cfg;
  tried = true;

  if (!LittleFS.begin(false)) {          // false: never format the flash by accident
    Serial.println("Config: LittleFS not available (upload the filesystem image)");
    return cfg;
  }

  File f = LittleFS.open("/config.txt", "r");
  if (!f) {
    Serial.println("Config: /config.txt not found");
    LittleFS.end();
    return cfg;
  }

  while (f.available()) parseLine(f.readStringUntil('\n'));
  f.close();
  LittleFS.end();

  cfg.loaded = true;
  Serial.printf("Config: user_id=%s location=%s server=%s api_key=%s\n",
                cfg.userId.c_str(), cfg.location.c_str(),
                cfg.server.length() ? cfg.server.c_str() : "(none)",
                cfg.apiKey.length() ? "(set)" : "MISSING");   // never print the key itself
  return cfg;
}
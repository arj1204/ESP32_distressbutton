#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <time.h>
#include "config.h"
#include "secrets.h"
#include "wifi_network.h"
#include "device_config.h"

#if ENABLE_WIFI_SETUP
#include <WiFiMulti.h>
#include <WiFiManager.h>
#endif

static const size_t URL_LEN = 129;   // longest server address we keep, plus 1

// Turns what someone typed ("192.168.1.5:8000", "http://host:8000/") into a full alert URL.
static void makeAlertUrl(const char* typed, char* out, size_t len) {
  const char* scheme = strstr(typed, "://") ? "" : "http://";
  const char* path   = strstr(typed, "/api/alert") ? "" : "/api/alert";
  size_t n = strlen(typed);
  if (n > 0 && typed[n - 1] == '/' && path[0]) n--;           // drop a trailing slash
  snprintf(out, len, "%s%.*s%s", scheme, (int)n, typed, path);
}

// Copies a String into out, escaping characters that would break JSON.
static void jsonEscape(const String& in, char* out, size_t len) {
  size_t o = 0;
  for (size_t i = 0; i < in.length() && o + 2 < len; i++) {
    char c = in[i];
    if (c == '"' || c == '\\') { out[o++] = '\\'; out[o++] = c; }
    else if ((uint8_t)c < 0x20) { out[o++] = ' '; }
    else                        { out[o++] = c; }
  }
  out[o] = '\0';
}

// ============================================================
//  SAVED WIFI NETWORKS AND SETUP PAGE  (ENABLE_WIFI_SETUP = 1)
//  Flash namespace "wifi": n = count, sN = network name, pN = password,
//  uN = server address typed for that network ("" = use /config.txt or SERVER_URL)
// ============================================================
#if ENABLE_WIFI_SETUP
static const uint8_t MAX_NETWORKS = 5;

// Builds a flash key such as "s0", "p0" or "u0".
static void makeKey(char* out, char prefix, uint8_t i) {
  snprintf(out, 4, "%c%u", prefix, (unsigned)i);
}

uint8_t savedNetworkCount() {
  Preferences p;
  p.begin("wifi", true);
  uint8_t n = p.getUChar("n", 0);
  p.end();
  return n;
}

// Saves a network. Same name again: updates it.
// All slots full: nothing is saved and false is returned (use the erase combo first).
static bool saveNetwork(const String& ssid, const String& pass, const String& server) {
  char ks[4], kp[4], ku[4];
  Preferences p;
  p.begin("wifi", false);
  uint8_t n = p.getUChar("n", 0);

  for (uint8_t i = 0; i < n; i++) {                  // already saved? update it
    makeKey(ks, 's', i);
    if (p.getString(ks, "") == ssid) {
      makeKey(kp, 'p', i);  p.putString(kp, pass);
      makeKey(ku, 'u', i);  p.putString(ku, server);
      p.end();
      return true;
    }
  }

  if (n >= MAX_NETWORKS) {                           // full: refuse, keep the existing ones
    Serial.println("WiFi: Saved slots FULL!");
    p.end();
    return false;
  }

  makeKey(ks, 's', n);  p.putString(ks, ssid);
  makeKey(kp, 'p', n);  p.putString(kp, pass);
  makeKey(ku, 'u', n);  p.putString(ku, server);
  p.putUChar("n", n + 1);
  p.end();
  return true;
}

// Server address typed on the setup page for this network ("" if none).
static String typedServerFor(const String& ssid) {
  char ks[4], ku[4];
  String server;
  Preferences p;
  p.begin("wifi", true);
  uint8_t n = p.getUChar("n", 0);
  for (uint8_t i = 0; i < n; i++) {
    makeKey(ks, 's', i);
    if (p.getString(ks, "") == ssid) {
      makeKey(ku, 'u', i);
      server = p.getString(ku, "");
      break;
    }
  }
  p.end();
  return server;
}

// Opens the device's own WiFi network and a setup page. Blocks until saved or timed out.
// Returns true only if the network was really saved.
bool runSetupPortal(uint16_t timeoutSec) {
  char apName[40];
  snprintf(apName, sizeof(apName), "Distress-Setup-%s", DEVICE_ID);
  char infoHtml[120];
  snprintf(infoHtml, sizeof(infoHtml), "<p>Device ID: <b>%s</b></p>", DEVICE_ID);

  WiFiManager wm;
  WiFiManagerParameter info(infoHtml);
  WiFiManagerParameter serverField("server",
      "Server address, e.g. 192.168.1.5:8000 (leave empty to use the config file)",
      "", URL_LEN - 1);
  wm.addParameter(&info);
  wm.addParameter(&serverField);
  wm.setConfigPortalTimeout(timeoutSec);

  Serial.printf("Setup page open: join WiFi \"%s\", then open http://192.168.4.1\n", apName);
  if (!wm.startConfigPortal(apName, SETUP_AP_PASS)) {
    Serial.println("Setup page closed without saving");
    return false;
  }

  if (!saveNetwork(WiFi.SSID(), WiFi.psk(), String(serverField.getValue()))) {
    Serial.printf("Setup: NOT saved, all %u slots are full. Hold the two combo buttons for "
                  "10 s to erase them, then add the network again.\n", (unsigned)MAX_NETWORKS);
    return false;
  }
  Serial.printf("Setup: saved \"%s\" (%u of %u slots used), server: %s\n",
                WiFi.SSID().c_str(), (unsigned)savedNetworkCount(), (unsigned)MAX_NETWORKS,
                strlen(serverField.getValue()) ? serverField.getValue() : "from config file");
  return true;
}

// Erases every saved network and typed server address (two-button reset combo).
void forgetAllNetworks() {
  Preferences p;
  p.begin("wifi", false);
  p.clear();
  p.end();
}
#endif  // ENABLE_WIFI_SETUP

// ============================================================
//  WIFI
// ============================================================
bool connectWiFi(uint32_t timeoutMs) {
  if (WiFi.status() == WL_CONNECTED) return true;   // already connected earlier in this wake

  uint32_t t0 = millis();
#if ENABLE_WIFI_SETUP
  WiFiMulti multi;                                  // tries every saved network, joins the strongest
  char ks[4], kp[4];
  Preferences p;
  p.begin("wifi", true);
  uint8_t n = p.getUChar("n", 0);
  for (uint8_t i = 0; i < n; i++) {
    makeKey(ks, 's', i);
    makeKey(kp, 'p', i);
    String s  = p.getString(ks, "");
    String pw = p.getString(kp, "");
    multi.addAP(s.c_str(), pw.c_str());
  }
  p.end();
  if (n == 0) {
    Serial.println("WiFi: no saved networks. Hold the setup button while powering on to add one.");
    return false;
  }
  WiFi.mode(WIFI_STA);
  while (multi.run(5000) != WL_CONNECTED && millis() - t0 < timeoutMs) delay(100);
#else
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < timeoutMs) delay(100);
#endif

  bool ok = (WiFi.status() == WL_CONNECTED);
  if (ok) Serial.printf("WiFi: connected to %s | ESP32 IP: %s\n",
                        WiFi.SSID().c_str(), WiFi.localIP().toString().c_str());
  else    Serial.println("WiFi: FAILED");
  return ok;
}

void wifiOff() {
  if (WiFi.getMode() == WIFI_OFF) return;           // never turned on during this wake
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
}

// ============================================================
//  WHERE TO SEND
//  Order: address typed on the setup page for this network
//       > "server=" line in /config.txt > SERVER_URL in config.h
// ============================================================
static bool findServer(char* out, size_t len) {
#if ENABLE_WIFI_SETUP
  String typed = typedServerFor(WiFi.SSID());
  if (typed.length() > 0) { makeAlertUrl(typed.c_str(), out, len); return true; }
#endif
  const DeviceConfig& dc = deviceConfig();
  if (dc.server.length() > 0) { makeAlertUrl(dc.server.c_str(), out, len); return true; }
  if (SERVER_URL[0]) { snprintf(out, len, "%s", SERVER_URL); return true; }
  return false;
}

// ============================================================
//  SENDING
// ============================================================
static int postAlert(const char* url, uint32_t eventId, uint8_t type, uint16_t batteryMv) {
  const DeviceConfig& dc = deviceConfig();
  char uid[40], uinfo[80], loc[80];
  jsonEscape(dc.userId,   uid,   sizeof(uid));
  jsonEscape(dc.userInfo, uinfo, sizeof(uinfo));
  jsonEscape(dc.location, loc,   sizeof(loc));

  char body[400];
  snprintf(body, sizeof(body),
    "{\"device_id\":\"%s\",\"user_id\":\"%s\",\"user_info\":\"%s\",\"location\":\"%s\","
    "\"event_id\":\"%lu\",\"ts\":%lu,"
    "\"battery_mv\":%u,\"rssi\":%d,\"type\":%u}",
    DEVICE_ID, uid, uinfo, loc,
    (unsigned long)eventId, (unsigned long)time(nullptr),
    (unsigned)batteryMv, (int)WiFi.RSSI(), (unsigned)type);
  Serial.printf("Sending to %s: %s\n", url, body);

  WiFiClient plain;
  WiFiClientSecure secure;
  HTTPClient http;
  if (strncmp(url, "https://", 8) == 0) {
    secure.setInsecure();            // TESTING ONLY: encrypts but does not verify the server.
                                     // For real use: secure.setCACert(rootCaPem);
    http.begin(secure, url);
  } else {
    http.begin(plain, url);
  }
  http.setTimeout(8000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-Key", dc.apiKey.c_str());   // from config.txt (api_key=...)
  int code = http.POST(body);
  if (code < 0) Serial.printf("POST error: %s\n", HTTPClient::errorToString(code).c_str());
  else          Serial.printf("Server replied: %d\n", code);
  http.end();
  return code;
}

int sendAlert(uint32_t eventId, uint8_t type, uint16_t batteryMv) {
  if (deviceConfig().apiKey.length() == 0) {                     // checked first: no WiFi time wasted
    Serial.println("No API key: add a line api_key=... to config.txt "
                   "(the same value as DEVICE_API_KEY in the server's .env)");
    return -102;
  }
  if (!connectWiFi(WIFI_TIMEOUT_MS)) return -100;                // no WiFi
  char url[URL_LEN];
  if (!findServer(url, sizeof(url))) {
    Serial.println("No server address: none typed on the setup page, none in /config.txt, SERVER_URL empty");
    return -101;
  }
  return postAlert(url, eventId, type, batteryMv);
}
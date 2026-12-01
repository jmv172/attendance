/*
  J-SPARK Smart Attendance - ESP8266 + MFRC522
  Wiring (NodeMCU):
    MFRC522 SDA/SS -> D2 (GPIO4)
    MFRC522 SCK    -> D5 (GPIO14)
    MFRC522 MOSI   -> D7 (GPIO13)
    MFRC522 MISO   -> D6 (GPIO12)
    MFRC522 RST    -> D1 (GPIO5)
    MFRC522 3.3V   -> 3V3
    MFRC522 GND    -> GND

  IMPORTANT:
  - Replace WIFI_NAME, WIFI_PASSWORD, SERVER_URL and DEVICE_KEY.
  - SERVER_URL must use your Flask computer's LAN IPv4 address, e.g.
    http://192.168.1.20:5000 (NOT 127.0.0.1).
  - Keep DEVICE_KEY private. Do not upload a real key to a public GitHub repo.
  - Flask's development server is local-network only; do not expose it publicly.
*/
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <SPI.h>
#include <MFRC522.h>

#define SS_PIN D2
#define RST_PIN D1
MFRC522 rfid(SS_PIN, RST_PIN);

const char* WIFI_NAME = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL = "http://192.168.1.20:5000/api/scan";
const char* DEVICE_KEY = "PASTE_DEVICE_KEY_HERE";

unsigned long lastScanMs = 0;
const unsigned long SCAN_COOLDOWN_MS = 2500;

String uidToString(MFRC522::Uid *uid) {
  String result = "";
  for (byte i = 0; i < uid->size; i++) {
    if (uid->uidByte[i] < 0x10) result += "0";
    result += String(uid->uidByte[i], HEX);
  }
  result.toUpperCase();
  return result;
}

void setup() {
  Serial.begin(115200);
  SPI.begin();
  rfid.PCD_Init();

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("Wi-Fi connected. ESP IP: ");
  Serial.println(WiFi.localIP());
  Serial.println("Ready to scan RFID cards.");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.reconnect();
    delay(500);
    return;
  }

  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) {
    delay(30);
    return;
  }

  if (millis() - lastScanMs < SCAN_COOLDOWN_MS) {
    rfid.PICC_HaltA();
    rfid.PCD_StopCrypto1();
    return;
  }
  lastScanMs = millis();

  String uid = uidToString(&rfid.uid);
  Serial.print("Card UID: ");
  Serial.println(uid);

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(5000);
  if (http.begin(client, SERVER_URL)) {
    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Device-Key", DEVICE_KEY);
    String body = "{\"uid\":\"" + uid + "\"}";
    int code = http.POST(body);
    Serial.print("Server response code: ");
    Serial.println(code);
    if (code > 0) {
      Serial.println(http.getString());
    } else {
      Serial.println("Could not reach Flask server.");
    }
    http.end();
  } else {
    Serial.println("HTTP connection setup failed.");
  }

  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();
  delay(250);
}

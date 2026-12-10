// HLK-LD2410 24GHz mmWave Radar -> Arduino UNO Q STM32U585 Bridge
// Wiring (3.3V logic):
//   LD2410 TX -> UNO Q D0 (Serial1 RX)
//   LD2410 RX -> UNO Q D1 (Serial1 TX)
//   LD2410 VCC -> 5V (or 3.3V per module spec), GND -> GND
//
// Exposes RPC method "getRadar" over arduino-router (/var/run/arduino-router.sock).

#include "Arduino_RouterBridge.h"

#define RADAR_BAUD 256000
#define FRAME_LEN  23

static uint8_t frame[FRAME_LEN];
static int rxPos = 0;

static uint8_t targetState = 0;
static uint16_t movingDistance = 0;
static uint8_t movingEnergy = 0;
static uint16_t stationaryDistance = 0;
static uint8_t stationaryEnergy = 0;
static uint16_t detectionDistance = 0;
static unsigned long lastFrameMs = 0;

static void parseRadarStream() {
  while (Serial1.available()) {
    uint8_t b = (uint8_t)Serial1.read();

    // Sync on 4-byte header: F4 F3 F2 F1
    if (rxPos == 0 && b != 0xF4) continue;
    if (rxPos == 1 && b != 0xF3) { rxPos = (b == 0xF4) ? 1 : 0; continue; }
    if (rxPos == 2 && b != 0xF2) { rxPos = 0; continue; }
    if (rxPos == 3 && b != 0xF1) { rxPos = 0; continue; }

    frame[rxPos++] = b;

    if (rxPos == FRAME_LEN) {
      if (frame[19] == 0xF8 && frame[20] == 0xF7 &&
          frame[21] == 0xF6 && frame[22] == 0xF5) {
        targetState = frame[8];
        movingDistance = (uint16_t)frame[9] | ((uint16_t)frame[10] << 8);
        movingEnergy = frame[11];
        stationaryDistance = (uint16_t)frame[12] | ((uint16_t)frame[13] << 8);
        stationaryEnergy = frame[14];
        detectionDistance = (uint16_t)frame[15] | ((uint16_t)frame[16] << 8);
        lastFrameMs = millis();
      }
      rxPos = 0;
    }
  }
}

String getRadar() {
  bool online = (lastFrameMs != 0 && (millis() - lastFrameMs) < 2000);
  String json = "{";
  json += "\"online\":" + String(online ? "true" : "false");
  json += ",\"targetState\":" + String(targetState);
  json += ",\"movingDistance\":" + String(movingDistance);
  json += ",\"movingEnergy\":" + String(movingEnergy);
  json += ",\"stationaryDistance\":" + String(stationaryDistance);
  json += ",\"stationaryEnergy\":" + String(stationaryEnergy);
  json += ",\"detectionDistance\":" + String(detectionDistance);
  json += "}";
  return json;
}

void setup() {
  Serial1.begin(RADAR_BAUD);
  Bridge.begin();
  Bridge.provide_safe("getRadar", getRadar);
}

void loop() {
  parseRadarStream();
}

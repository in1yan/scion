#include <WiFi.h>
#include <WiFiUdp.h>

const char *WIFI_SSID = "Malarvizhi";
const char *WIFI_PASSWORD = "12345678";
const IPAddress PHONE_IP(192, 168, 43, 17); // Set to the phone's IP on this network
constexpr uint16_t PHONE_PORT = 47474;
constexpr uint16_t LOCAL_UDP_PORT = 47474;

WiFiUDP udp;

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println();
  Serial.print("ESP32 IP: ");
  Serial.println(WiFi.localIP());

  if (!udp.begin(LOCAL_UDP_PORT)) {
    Serial.println("Could not open UDP socket.");
    return;
  }

  Serial.println("Type 't' in Serial Monitor to send a SCION trigger.");
}

void loop() {
  while (Serial.available() > 0) {
    const int input = Serial.read();
    if (input == 't' || input == 'T') {
      sendScionTrigger();
    }
  }

  const int packetSize = udp.parsePacket();
  if (packetSize > 0) {
    char packet[64];
    const int length = udp.read(packet, sizeof(packet) - 1);
    if (length >= 0) {
      packet[length] = '\0';
      Serial.print("Phone reply: ");
      Serial.println(packet);
    }
  }
}

void sendScionTrigger() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Wi-Fi is disconnected.");
    return;
  }

  if (!udp.beginPacket(PHONE_IP, PHONE_PORT)) {
    Serial.println("Could not prepare UDP packet.");
    return;
  }

  udp.print("SCION-RESCUE");
  if (udp.endPacket()) {
    Serial.println("SCION trigger sent; waiting for SCION-ACK.");
  } else {
    Serial.println("Could not send UDP packet.");
  }
}

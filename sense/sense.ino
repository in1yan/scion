// SCION Phase 1 (v2): single moving ESP32 probe-request sniffer with pose tagging
// Board: any ESP32 / ESP32-S3 (Arduino-ESP32 core). Serial at 115200.
//
// Output (CSV, one line per probe request):
//   node,local_ts_us,channel,rssi,src_mac,seq,retry,ie_hash,x_m,y_m,heading_deg,pose_age_ms
// Lines starting with '#' are status lines, not data.
//
// Pose input (text line, from the logger script or a rover controller):
//   POSE,x_m,y_m,heading_deg      (heading optional: POSE,x_m,y_m)
// Every probe request is stamped with the latest pose and how old that pose is.
// No pose yet -> x,y,heading print as nan and pose_age_ms is -1.

#include <WiFi.h>
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"

#define NODE_ID  "R1"  // rover node name
#define CHANNEL  6     // fixed sniffing channel

// Optional: receive POSE lines on UART2 from a rover controller instead of USB serial.
// Uncomment and check the pins for your board.
// #define POSE_ON_UART2
// #define POSE_RX 16
// #define POSE_TX 17

typedef struct {
  float x, y, h;
  uint32_t t_ms;
  bool valid;
} Pose;

typedef struct {
  uint32_t ts_us;
  uint8_t  channel;
  int8_t   rssi;
  uint8_t  mac[6];
  uint16_t seq;
  uint8_t  retry;
  uint32_t ie_hash;
  Pose     pose;
  int32_t  pose_age_ms;
} Frame;

static QueueHandle_t q;
static portMUX_TYPE poseMux = portMUX_INITIALIZER_UNLOCKED;
static Pose g_pose = { NAN, NAN, NAN, 0, false };
static volatile uint32_t cnt_mgmt = 0, cnt_probe = 0, cnt_dropped = 0;

static uint32_t fnv1a(const uint8_t *d, int n) {
  uint32_t h = 2166136261u;
  for (int i = 0; i < n; i++) { h ^= d[i]; h *= 16777619u; }
  return h;
}

// Runs in the Wi-Fi task: keep it short, no printing here.
static void sniffer_cb(void *buf, wifi_promiscuous_pkt_type_t type) {
  if (type != WIFI_PKT_MGMT) return;
  cnt_mgmt++;
  const wifi_promiscuous_pkt_t *pkt = (const wifi_promiscuous_pkt_t *)buf;
  const uint8_t *p = pkt->payload;
  int len = pkt->rx_ctrl.sig_len - 4;           // drop 4-byte FCS
  if (len < 24) return;
  if (p[0] != 0x40) return;                     // probe request only

  cnt_probe++;
  Frame f;
  f.ts_us   = pkt->rx_ctrl.timestamp;
  f.channel = pkt->rx_ctrl.channel;
  f.rssi    = pkt->rx_ctrl.rssi;
  memcpy(f.mac, p + 10, 6);                     // addr2 = source
  uint16_t sc = p[22] | (p[23] << 8);
  f.seq     = sc >> 4;
  f.retry   = (p[1] & 0x08) ? 1 : 0;
  f.ie_hash = fnv1a(p + 24, len - 24);          // tagged parameters

  portENTER_CRITICAL(&poseMux);
  f.pose = g_pose;                              // pose at capture time
  portEXIT_CRITICAL(&poseMux);
  f.pose_age_ms = f.pose.valid ? (int32_t)(millis() - f.pose.t_ms) : -1;

  if (xQueueSend(q, &f, 0) != pdTRUE) cnt_dropped++;
}

// ---- pose line parser ----
static char lineBuf[80];
static uint8_t lineLen = 0;

static void parseLine(const char *s) {
  if (strncmp(s, "POSE,", 5) != 0) return;
  float x, y, h = NAN;
  int n = sscanf(s + 5, "%f,%f,%f", &x, &y, &h);
  if (n < 2) return;
  if (n < 3) h = NAN;
  portENTER_CRITICAL(&poseMux);
  g_pose.x = x; g_pose.y = y; g_pose.h = h;
  g_pose.t_ms = millis(); g_pose.valid = true;
  portEXIT_CRITICAL(&poseMux);
}

static void pollPose(Stream &s) {
  while (s.available()) {
    char c = s.read();
    if (c == '\n' || c == '\r') {
      if (lineLen) { lineBuf[lineLen] = 0; parseLine(lineBuf); lineLen = 0; }
    } else if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    }
  }
}

void setup() {
  Serial.begin(115200);
#ifdef POSE_ON_UART2
  Serial2.begin(115200, SERIAL_8N1, POSE_RX, POSE_TX);
#endif
  delay(500);
  q = xQueueCreate(256, sizeof(Frame));

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  esp_wifi_set_promiscuous(false);
  wifi_promiscuous_filter_t filt = { .filter_mask = WIFI_PROMIS_FILTER_MASK_MGMT };
  esp_wifi_set_promiscuous_filter(&filt);
  esp_wifi_set_promiscuous_rx_cb(&sniffer_cb);
  esp_wifi_set_promiscuous(true);
  esp_wifi_set_channel(CHANNEL, WIFI_SECOND_CHAN_NONE);

  Serial.printf("#START,node=%s,channel=%d\n", NODE_ID, CHANNEL);
  Serial.println("#COLUMNS,node,local_ts_us,channel,rssi,src_mac,seq,retry,ie_hash,x_m,y_m,heading_deg,pose_age_ms");
}

void loop() {
  static uint32_t last_status = 0;

#ifdef POSE_ON_UART2
  pollPose(Serial2);
#else
  pollPose(Serial);
#endif

  Frame f;
  while (xQueueReceive(q, &f, 0) == pdTRUE) {
    char pose_str[48];
    if (f.pose.valid) {
      if (isnan(f.pose.h))
        snprintf(pose_str, sizeof(pose_str), "%.3f,%.3f,nan,%ld", f.pose.x, f.pose.y, (long)f.pose_age_ms);
      else
        snprintf(pose_str, sizeof(pose_str), "%.3f,%.3f,%.1f,%ld", f.pose.x, f.pose.y, f.pose.h, (long)f.pose_age_ms);
    } else {
      snprintf(pose_str, sizeof(pose_str), "nan,nan,nan,-1");
    }
    Serial.printf("%s,%u,%u,%d,%02x:%02x:%02x:%02x:%02x:%02x,%u,%u,%08x,%s\n",
                  NODE_ID, f.ts_us, f.channel, f.rssi,
                  f.mac[0], f.mac[1], f.mac[2], f.mac[3], f.mac[4], f.mac[5],
                  f.seq, f.retry, f.ie_hash, pose_str);
  }

  if (millis() - last_status > 5000) {
    last_status = millis();
    Serial.printf("#STATUS,node=%s,uptime_ms=%lu,mgmt=%lu,probe=%lu,dropped=%lu\n",
                  NODE_ID, (unsigned long)millis(), (unsigned long)cnt_mgmt,
                  (unsigned long)cnt_probe, (unsigned long)cnt_dropped);
  }
  delay(2);
}

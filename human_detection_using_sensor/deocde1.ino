
#include <WiFi.h>
#include <WebServer.h>

// ---------------- WIFI ----------------

const char* ssid = "LD2410_RADAR";
const char* password = "radar123";

WebServer server(80);

// ---------------- UART ----------------

#define RADAR_RX 16
#define RADAR_TX 17

// ---------------- RADAR DATA ----------------

uint8_t frame[23];
int rxPos = 0;

uint8_t targetState = 0;

uint16_t movingDistance = 0;
uint8_t movingEnergy = 0;

uint16_t stationaryDistance = 0;
uint8_t stationaryEnergy = 0;

uint16_t detectionDistance = 0;

unsigned long lastFrameMs = 0;

// ---------------- HTML DASHBOARD ----------------

const char PAGE[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">

<title>LD2410 Radar Dashboard</title>

<style>
body {
  margin: 0;
  font-family: Arial, sans-serif;
  background: #101827;
  color: white;
}

header {
  padding: 20px;
  background: #172438;
  text-align: center;
}

h2 { margin: 5px; }

.status {
  margin-top: 10px;
  color: #f87171;
}

.container {
  padding: 15px;
  max-width: 1000px;
  margin: auto;
}

.cards {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
}

.card {
  background: #1e293b;
  padding: 20px;
  border-radius: 12px;
}

.card p {
  color: #94a3b8;
  margin: 0;
}

.value {
  font-size: 30px;
  font-weight: bold;
  margin-top: 12px;
}

.green { color: #4ade80; }
.blue { color: #60a5fa; }
.orange { color: #fb923c; }

.panel {
  background: #1e293b;
  margin-top: 15px;
  padding: 18px;
  border-radius: 12px;
}

canvas {
  width: 100%;
  height: 220px;
}

.bar {
  height: 12px;
  background: #334155;
  border-radius: 10px;
  overflow: hidden;
  margin: 10px 0 18px;
}

.fill {
  height: 100%;
  width: 0%;
  background: #4ade80;
  transition: width 0.2s;
}

.footer {
  color: #94a3b8;
  text-align: center;
  padding: 20px;
  font-size: 12px;
}

@media(max-width: 400px) {
  .value { font-size: 24px; }
}
</style>
</head>

<body>

<header>
  <h2>LD2410 RADAR MONITOR</h2>
  <div id="connection" class="status">
    Connecting to ESP32...
  </div>
</header>

<div class="container">

<div class="cards">

  <div class="card">
    <p>Moving Distance</p>
    <div class="value green" id="moving">-- cm</div>
  </div>

  <div class="card">
    <p>Moving Energy</p>
    <div class="value blue" id="movingEnergy">--</div>
  </div>

  <div class="card">
    <p>Stationary Distance</p>
    <div class="value orange" id="stationary">-- cm</div>
  </div>

  <div class="card">
    <p>Stationary Energy</p>
    <div class="value blue" id="stationaryEnergy">--</div>
  </div>

</div>

<div class="panel">
  <h3>Human Detection Status</h3>
  <div class="value" id="target">Waiting...</div>
  <p>Detection distance: <b id="detection">-- cm</b></p>
</div>

<div class="panel">
  <h3>Moving Energy</h3>
  <div class="bar">
    <div class="fill" id="movingBar"></div>
  </div>

  <h3>Stationary Energy</h3>
  <div class="bar">
    <div class="fill" id="stationaryBar"
         style="background:#60a5fa"></div>
  </div>
</div>

<div class="panel">
  <h3>Distance History</h3>
  <canvas id="chart"></canvas>
  <p style="color:#4ade80">Green: Moving distance</p>
  <p style="color:#60a5fa">Blue: Stationary distance</p>
</div>

<div class="footer">
  ESP32 + HLK-LD2410 | Live monitoring
  <br><span id="updated">Waiting for data</span>
</div>

</div>

<script>

const historyMoving = [];
const historyStationary = [];
const MAX_POINTS = 60;

function updateChart() {

  const canvas = document.getElementById("chart");
  const ctx = canvas.getContext("2d");

  const w = canvas.width = canvas.clientWidth * devicePixelRatio;
  const h = canvas.height = 220 * devicePixelRatio;

  ctx.clearRect(0, 0, w, h);

  let maxVal = 600;

  function drawLine(data, color) {

    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2 * devicePixelRatio;

    data.forEach((value, i) => {

      const x = i * w / (MAX_POINTS - 1);
      const y = h - (value / maxVal) * h;

      if (i === 0)
        ctx.moveTo(x, y);
      else
        ctx.lineTo(x, y);
    });

    ctx.stroke();
  }

  drawLine(historyMoving, "#4ade80");
  drawLine(historyStationary, "#60a5fa");
}

async function getData() {

  try {

    const response = await fetch("/data", {
      cache: "no-store"
    });

    const d = await response.json();

    if (!d.online) {
      document.getElementById("connection").innerText =
        "No radar data received";
      document.getElementById("connection").style.color =
        "#f87171";
      return;
    }

    document.getElementById("connection").innerText =
      "ESP32 Connected | Radar Online";

    document.getElementById("connection").style.color =
      "#4ade80";

    document.getElementById("moving").innerText =
      d.movingDistance + " cm";

    document.getElementById("movingEnergy").innerText =
      d.movingEnergy + " / 100";

    document.getElementById("stationary").innerText =
      d.stationaryDistance + " cm";

    document.getElementById("stationaryEnergy").innerText =
      d.stationaryEnergy + " / 100";

    document.getElementById("detection").innerText =
      d.detectionDistance + " cm";

    let status = "No Target";

    if (d.targetState === 1)
      status = "Moving Target Detected";

    if (d.targetState === 2)
      status = "Stationary Target Detected";

    if (d.targetState === 3)
      status = "Moving + Stationary Target";

    document.getElementById("target").innerText = status;

    document.getElementById("target").style.color =
      d.targetState ? "#4ade80" : "#f87171";

    document.getElementById("movingBar").style.width =
      Math.min(d.movingEnergy, 100) + "%";

    document.getElementById("stationaryBar").style.width =
      Math.min(d.stationaryEnergy, 100) + "%";

    historyMoving.push(d.targetState & 1
      ? d.movingDistance : 0);

    historyStationary.push(d.targetState & 2
      ? d.stationaryDistance : 0);

    if (historyMoving.length > MAX_POINTS) {
      historyMoving.shift();
      historyStationary.shift();
    }

    updateChart();

    document.getElementById("updated").innerText =
      "Last update: " + new Date().toLocaleTimeString();

  } catch (error) {

    document.getElementById("connection").innerText =
      "Connection lost";
  }
}

setInterval(getData, 250);
getData();

</script>

</body>
</html>
)rawliteral";

// ---------------- RADAR PARSER ----------------

void readRadar() {

  while (Serial2.available()) {

    uint8_t data = Serial2.read();

    const uint8_t header[] = {
      0xF4, 0xF3, 0xF2, 0xF1
    };

    if (rxPos < 4) {

      if (data == header[rxPos]) {
        frame[rxPos++] = data;
      }
      else {
        rxPos = (data == 0xF4) ? 1 : 0;

        if (rxPos == 1)
          frame[0] = data;
      }

      continue;
    }

    frame[rxPos++] = data;

    if (rxPos == 23) {

      if (frame[4] == 0x0D &&
          frame[5] == 0x00 &&
          frame[6] == 0x02 &&
          frame[7] == 0xAA &&
          frame[17] == 0x55 &&
          frame[18] == 0x00 &&
          frame[19] == 0xF8 &&
          frame[20] == 0xF7 &&
          frame[21] == 0xF6 &&
          frame[22] == 0xF5) {

        targetState = frame[8];

        movingDistance =
          (uint16_t)frame[9] |
          ((uint16_t)frame[10] << 8);

        movingEnergy = frame[11];

        stationaryDistance =
          (uint16_t)frame[12] |
          ((uint16_t)frame[13] << 8);

        stationaryEnergy = frame[14];

        detectionDistance =
          (uint16_t)frame[15] |
          ((uint16_t)frame[16] << 8);

        lastFrameMs = millis();
      }

      rxPos = 0;
    }
  }
}

// ---------------- JSON ENDPOINT ----------------

void sendData() {

  bool online = (lastFrameMs != 0 &&
                 millis() - lastFrameMs < 2000);

  String json = "{";

  json += "\"online\":";
  json += online ? "true" : "false";

  json += ",\"targetState\":";
  json += targetState;

  json += ",\"movingDistance\":";
  json += movingDistance;

  json += ",\"movingEnergy\":";
  json += movingEnergy;

  json += ",\"stationaryDistance\":";
  json += stationaryDistance;

  json += ",\"stationaryEnergy\":";
  json += stationaryEnergy;

  json += ",\"detectionDistance\":";
  json += detectionDistance;

  json += "}";

  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", json);
}

// ---------------- SETUP ----------------

void setup() {

  Serial.begin(115200);

  Serial2.begin(
    256000,
    SERIAL_8N1,
    RADAR_RX,
    RADAR_TX
  );

  WiFi.mode(WIFI_AP);

  WiFi.softAP(ssid, password);

  Serial.println();
  Serial.println("LD2410 DASHBOARD STARTED");

  Serial.print("WiFi Name: ");
  Serial.println(ssid);

  Serial.print("Dashboard IP: ");
  Serial.println(WiFi.softAPIP());

  server.on("/", []() {
    server.send_P(200, "text/html", PAGE);
  });

  server.on("/data", HTTP_GET, sendData);

  server.begin();

  Serial.println("Web server ready!");
}

// ---------------- LOOP ----------------

void loop() {

  readRadar();

  server.handleClient();
}

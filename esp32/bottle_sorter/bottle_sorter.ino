// Bottle sorter: conveyor relay + IR sensor + reject servo + 16x2 I2C LCD.
// Talks to `python bottle.py gui` over USB serial at 115200:
//   ESP32 -> PC: BOTTLE      PC -> ESP32: GOOD | BAD
// Web page on port 80 (see page.h): live status/counts, pause belt, reset counts.
// Libraries (Arduino Library Manager): ESP32Servo, LiquidCrystal I2C (Frank de Brabander)

#include <ESP32Servo.h>
#include <LiquidCrystal_I2C.h>
#include <WiFi.h>
#include <WebServer.h>
#include "page.h"

// --- WiFi: joins your network; if that fails within 10 s, makes its own "BottleSorter" network ---
const char *WIFI_SSID = "your-wifi";
const char *WIFI_PASS = "your-password";
const char *AP_SSID = "BottleSorter";
const char *AP_PASS = "bottle123";      // min 8 chars

// --- wiring ---
const int SENSOR_PIN = 27;  // IR obstacle sensor OUT, LOW = bottle in front of camera
const int RELAY_PIN = 26;   // conveyor motor relay IN
const int SERVO_PIN = 13;   // pusher servo signal
// LCD: SDA = 21, SCL = 22

// --- calibration knobs ---
const int RELAY_ON = LOW;               // most relay modules are active-LOW; set HIGH if yours isn't
const int SERVO_REST = 0;               // pusher retracted angle
const int SERVO_PUSH = 90;              // pusher extended angle, tune so it clears the belt
const unsigned long PUSH_MS = 500;      // time to hold the pusher out
const unsigned long SETTLE_MS = 300;    // let bottle stop wobbling before the camera looks
const unsigned long REPLY_MS = 5000;    // no PC answer in this long = reject
const unsigned long LEAVE_MS = 4000;    // max wait for a good bottle to roll off the sensor

LiquidCrystal_I2C lcd(0x27, 16, 2);     // try 0x3F if the screen stays blank
Servo pusher;
WebServer server(80);
int good = 0, bad = 0;
bool paused = false;
char status[17] = "Starting";

void conveyor(bool on) { digitalWrite(RELAY_PIN, on ? RELAY_ON : !RELAY_ON); }
bool bottleHere() { return digitalRead(SENSOR_PIN) == LOW; }

void show(const char *top) {
  if (top != status) strlcpy(status, top, sizeof status);
  char bottom[17];
  snprintf(bottom, sizeof bottom, "Good:%-4d Bad:%d", good, bad);
  lcd.clear();
  lcd.print(top);
  lcd.setCursor(0, 1);
  lcd.print(bottom);
}

void sendStatus() {
  char json[96];
  snprintf(json, sizeof json, "{\"status\":\"%s\",\"good\":%d,\"bad\":%d,\"paused\":%s}",
           status, good, bad, paused ? "true" : "false");
  server.send(200, "application/json", json);
}

void startWeb() {
  lcd.clear();
  lcd.print("WiFi...");
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 20 && WiFi.status() != WL_CONNECTED; i++) delay(500);
  IPAddress ip;
  if (WiFi.status() == WL_CONNECTED) {
    ip = WiFi.localIP();
  } else {
    WiFi.disconnect();
    WiFi.mode(WIFI_AP);
    WiFi.softAP(AP_SSID, AP_PASS);
    ip = WiFi.softAPIP();
  }
  server.on("/", [] { server.send_P(200, "text/html", PAGE); });
  server.on("/status", sendStatus);
  server.on("/pause", [] {
    paused = !paused;
    bool idle = !strcmp(status, "Running") || !strcmp(status, "Paused");
    if (idle) show(paused ? "Paused" : "Running");  // mid-check: loop updates it after the verdict
    sendStatus();
  });
  server.on("/reset", [] { good = bad = 0; show(status); sendStatus(); });
  server.begin();
  lcd.clear();
  lcd.print("Web page at:");
  lcd.setCursor(0, 1);
  lcd.print(ip);
  delay(3000);
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(REPLY_MS);
  pinMode(SENSOR_PIN, INPUT_PULLUP);
  pinMode(RELAY_PIN, OUTPUT);
  pusher.attach(SERVO_PIN);
  pusher.write(SERVO_REST);
  lcd.init();
  lcd.backlight();
  startWeb();
  conveyor(true);
  show("Running");
}

void loop() {
  server.handleClient();
  conveyor(!paused);
  if (paused || !bottleHere()) return;

  conveyor(false);
  show("Bottle: checking");
  delay(SETTLE_MS);
  while (Serial.available()) Serial.read();  // drop stale bytes
  Serial.println("BOTTLE");

  String reply;
  unsigned long t0 = millis();
  while (millis() - t0 < REPLY_MS) {  // keep the web page alive while waiting for the PC
    server.handleClient();
    if (Serial.available()) { reply = Serial.readStringUntil('\n'); break; }
  }
  reply.trim();

  if (reply == "GOOD") {
    good++;
    show("GOOD - pass");
  } else {
    bad++;  // BAD, garbage, or timeout: reject, never pass an unchecked bottle
    show(reply == "BAD" ? "BAD - reject" : "No PC - reject");
    pusher.write(SERVO_PUSH);
    delay(PUSH_MS);
    pusher.write(SERVO_REST);
    delay(PUSH_MS);
  }

  conveyor(!paused);
  t0 = millis();
  while (bottleHere() && millis() - t0 < LEAVE_MS) { server.handleClient(); delay(10); }  // don't re-trigger on same bottle
  delay(200);
  show(paused ? "Paused" : "Running");
}

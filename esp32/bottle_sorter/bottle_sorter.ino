// Bottle sorter: conveyor relay + IR sensor + reject servo + 16x2 I2C LCD.
// Talks to `python bottle.py gui` over USB serial at 115200:
//   ESP32 -> PC: BOTTLE      PC -> ESP32: GOOD | BAD
// Libraries (Arduino Library Manager): ESP32Servo, LiquidCrystal I2C (Frank de Brabander)

#include <ESP32Servo.h>
#include <LiquidCrystal_I2C.h>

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
int good = 0, bad = 0;

void conveyor(bool on) { digitalWrite(RELAY_PIN, on ? RELAY_ON : !RELAY_ON); }
bool bottleHere() { return digitalRead(SENSOR_PIN) == LOW; }

void show(const char *top) {
  char bottom[17];
  snprintf(bottom, sizeof bottom, "Good:%-4d Bad:%d", good, bad);
  lcd.clear();
  lcd.print(top);
  lcd.setCursor(0, 1);
  lcd.print(bottom);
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
  conveyor(true);
  show("Running");
}

void loop() {
  if (!bottleHere()) return;

  conveyor(false);
  show("Bottle: checking");
  delay(SETTLE_MS);
  while (Serial.available()) Serial.read();  // drop stale bytes
  Serial.println("BOTTLE");

  String reply = Serial.readStringUntil('\n');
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

  conveyor(true);
  unsigned long t0 = millis();
  while (bottleHere() && millis() - t0 < LEAVE_MS) delay(10);  // don't re-trigger on same bottle
  delay(200);
  show("Running");
}

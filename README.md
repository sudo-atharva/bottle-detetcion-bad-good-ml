# Bottle good/bad sorter

A conveyor sorter that lets one kind of bottle through and rejects everything else.

A webcam watches the belt. A pretrained detector finds bottles in the frame, and a small model you train on your own photos decides whether each bottle is **GOOD** (the bottle you want) or **BAD** (anything else). An ESP32 runs the conveyor: it stops the belt when a bottle arrives, asks the PC for a verdict, then either lets the bottle continue or pushes it off with a servo. A 16x2 LCD shows what is happening.

```
 belt runs ──► IR sensor sees bottle ──► ESP32 stops belt ──► PC checks camera
                                                                  │
                    ┌──────────────── GOOD ◄───────────────────────┤
                    ▼                                              ▼
              belt restarts                          BAD: servo pushes bottle off,
                                                          then belt restarts
```

## What's in the repo

| File | What it does |
|---|---|
| `bottle.py` | Everything on the PC side: training, checking photos, live camera view, and the sorter GUI |
| `esp32/bottle_sorter/bottle_sorter.ino` | ESP32 firmware: relay, IR sensor, servo, LCD, serial link to the PC |
| `install.bat` | One-click setup on Windows (Python 3.11.15, PyTorch, other packages) |
| `run.bat` | Menu to train, check photos, open the live view, or start the sorter GUI |
| `requirements.txt` | Python packages |

## What you need

**PC**
- Windows 10 or 11 (the `.bat` scripts are Windows-only; `bottle.py` itself also runs on Linux and macOS)
- A USB webcam pointed at the spot where bottles stop
- An internet connection for the first install (PyTorch is a large download)
- An NVIDIA GPU is optional. It makes things faster but everything works on CPU

**Hardware**
- ESP32 dev board, connected to the PC by USB
- IR obstacle sensor module (digital output, LOW when something is in front of it)
- 1-channel relay module that switches the conveyor motor
- Servo (SG90 for light bottles, MG996R for heavier ones) with an arm or paddle that pushes bottles off the belt
- 16x2 LCD with an I2C backpack (PCF8574)
- A separate 5 V supply for the servo

## 1. Install the PC software

Double-click `install.bat`. It:

1. Installs [uv](https://docs.astral.sh/uv/) if it's missing. uv is the tool used to get Python, because python.org has no Windows installer for Python 3.11.15.
2. Installs Python 3.11.15.
3. Creates a `.venv` folder for the project. If `.venv` is missing, broken, or was copied from another PC, it is rebuilt.
4. Installs PyTorch. If the PC has an NVIDIA GPU, the matching CUDA build is picked automatically; otherwise the CPU build is installed.
5. Installs the other packages: OpenCV, Pillow, pyserial.
6. Checks that PyTorch loads. If it fails with a "DLL load failed" error, it installs the Microsoft Visual C++ runtime, which fresh Windows installs often lack.
7. Creates the `data/good` and `data/bad` folders.

Don't copy the `.venv` folder between PCs. Run `install.bat` on each PC.

## 2. Wire the ESP32

| Part | ESP32 pin |
|---|---|
| IR sensor OUT | GPIO 27 |
| Relay IN | GPIO 26 |
| Servo signal | GPIO 13 |
| LCD SDA | GPIO 21 |
| LCD SCL | GPIO 22 |

- Put the IR sensor right where the camera looks, so a bottle stops in view.
- Power the servo from its own 5 V supply, not from the ESP32. Connect that supply's ground to the ESP32 ground, or the servo will jitter.
- The relay switches the conveyor motor's power. Use its COM and NO terminals so the belt is off when the relay is off.

## 3. Flash the ESP32

1. Install the [Arduino IDE](https://www.arduino.cc/en/software) and add ESP32 board support (Boards Manager, search "esp32" by Espressif).
2. In Library Manager, install **ESP32Servo** and **LiquidCrystal I2C** (by Frank de Brabander).
3. Open `esp32/bottle_sorter/bottle_sorter.ino`, select your ESP32 board and COM port, and upload.

The LCD should show `Running` and the belt should start.

### Web page

Before uploading, set `WIFI_SSID` and `WIFI_PASS` at the top of the sketch. At boot the LCD shows `Web page at:` and an IP address; open it in a browser on the same network to see live status and Good/Bad counts, pause the belt, and reset the counts. If the ESP32 can't join your WiFi within 10 seconds, it makes its own network `BottleSorter` (password `bottle123`) and the page is at `192.168.4.1`. The page itself is the HTML in `esp32/bottle_sorter/page.h`. It has no login, so anyone on the network can pause the belt.

### Settings at the top of the sketch

| Setting | Default | Change it when |
|---|---|---|
| `RELAY_ON` | `LOW` | The belt runs when it should be stopped. Most relay modules turn on with LOW; some need HIGH |
| `SERVO_REST` | `0` | The pusher isn't fully back out of the way |
| `SERVO_PUSH` | `90` | The pusher doesn't reach far enough to clear the belt |
| `PUSH_MS` | `500` | The pusher needs more or less time to knock the bottle off |
| `SETTLE_MS` | `300` | The camera sees the bottle still wobbling after the belt stops |
| `REPLY_MS` | `5000` | How long to wait for the PC. With no answer in time, the bottle is rejected |
| `LEAVE_MS` | `4000` | How long a good bottle gets to roll past the sensor before the next check |
| LCD address `0x27` | | The screen lights up but shows nothing. Try `0x3F` |

## 4. Collect training photos

The model has to learn what *your* good bottle looks like, and what everything else looks like.

1. Run `run.bat` and choose **4. Sorter GUI**.
2. Pick your camera from the **Camera** dropdown. Press **Refresh** if it isn't listed.
3. Before you have trained a model, detected bottles get a yellow box labelled "bottle (no model)".
4. Put your good bottle on the belt under the camera. Press **Save GOOD**, or hold the **g** key, while you turn and move it. Aim for 100–200 photos.
5. Do the same with every other bottle you can find, using **Save BAD** or the **b** key: other colours, other brands, crushed, without a cap. Aim for at least as many BAD photos as GOOD.

Only the area inside the box around the biggest bottle is saved, not the whole picture. That matters: during sorting the model only sees that cropped area, so training photos have to match.

Take the photos at the belt, in the same lighting it will run in. A model trained in a bright room will make mistakes in a dark workshop.

You can also add photos by hand to `data/good` and `data/bad`, but crop them tightly around the bottle.

## 5. Train the model

Close the GUI, run `run.bat`, and choose **1. Train model**.

Training runs 10 rounds and prints the accuracy on a held-back fifth of your photos after each one. When it finishes it saves `bottle_model.pt`. Expect a few minutes on CPU, much less on an NVIDIA GPU.

If accuracy stays low, add more photos, especially of the bottles it gets wrong, and train again.

## 6. Run the sorter

1. Plug the ESP32 into the PC by USB.
2. Run `run.bat`, choose **4. Sorter GUI**.
3. Pick the camera, then pick the ESP32's COM port from **ESP32 port**.
4. Bottles now get green (GOOD) or red (BAD) boxes with a confidence percentage.

When a bottle reaches the sensor:

1. The ESP32 stops the belt and shows `Bottle: checking`.
2. The GUI looks at the next 5 camera frames and averages how sure it is that the biggest bottle in view is good.
3. The GUI sends `GOOD` or `BAD` to the ESP32 and adds to the counters.
4. GOOD: the belt restarts. BAD: the servo pushes the bottle off, then the belt restarts.
5. The LCD shows the verdict and the running Good/Bad counts.

### When a bottle is rejected

A bottle is always rejected unless it is positively recognised as good. The sorter rejects it when:

- the model says it's not your bottle
- no bottle is detected in the frames (empty belt, a box, or something that isn't a bottle)
- the camera isn't open
- the PC doesn't answer within 5 seconds (GUI closed, USB unplugged)
- no model has been trained yet

## Other commands

`bottle.py` also works from the command line. Run these inside the project's `.venv` (`run.bat` activates it for you):

```
python bottle.py train                 # train from data/good and data/bad
python bottle.py check photo.jpg       # judge photos or a folder of photos
python bottle.py live 0                # live camera window with boxes (q to quit)
python bottle.py gui                   # the sorter GUI
python bottle.py selftest              # quick check of the GOOD/BAD decision logic
```

## Tuning the PC side

These are at the top of `bottle.py`:

| Setting | Default | What it does |
|---|---|---|
| `THRESHOLD` | `0.5` | How sure the model must be to call a bottle GOOD. Raise it to about `0.7` if wrong bottles get through |
| `DETECT_CONF` | `0.4` | How sure the detector must be that something is a bottle. Lower it if your bottle gets no box |
| `VOTE_FRAMES` | `5` | Frames averaged for each verdict. More frames are steadier but slower |
| `EPOCHS` | `10` | Training rounds |

## Serial protocol

If you want to drive the sorter from your own code: USB serial at 115200 baud, one message per line.

| Direction | Message | Meaning |
|---|---|---|
| ESP32 to PC | `BOTTLE` | Belt stopped, bottle is under the camera |
| PC to ESP32 | `GOOD` | Let it pass |
| PC to ESP32 | `BAD` | Push it off |

Anything else the ESP32 receives, or no reply within `REPLY_MS`, counts as BAD.

## Troubleshooting

| Problem | Fix |
|---|---|
| `install.bat` fails on PyTorch | Check the internet connection and run it again; the download is large. If it says "DLL load failed", the script installs the Visual C++ runtime. Run it once more afterwards |
| Camera missing from the dropdown | Close other apps that use the camera (Zoom, Teams, the Camera app), then press **Refresh** |
| COM port missing | Try another USB cable (some are charge-only). Install the ESP32's USB driver (CP210x or CH340, depending on the board) |
| Port error when picking the COM port | The Arduino Serial Monitor or another program has the port open. Close it |
| Your bottle gets no box | Lower `DETECT_CONF`, improve the lighting, or move the camera closer |
| Good bottles get rejected | Collect more GOOD photos in the real lighting and train again, or lower `THRESHOLD` a little |
| Wrong bottles get through | Add BAD photos of exactly those bottles and train again, or raise `THRESHOLD` |
| LCD backlight on but no text | Turn the contrast screw on the back of the I2C board, or change the address to `0x3F` |
| Belt never stops | Check the IR sensor's LED lights up when a bottle passes. Turn its sensitivity screw |
| Belt runs when it should stop | Flip `RELAY_ON` in the sketch |
| Same bottle checked twice | Increase `LEAVE_MS` |

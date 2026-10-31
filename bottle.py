"""Good/bad bottle classifier.

Put images in:
    data/good/*.jpg
    data/bad/*.jpg

Train:    python bottle.py train
Predict:  python bottle.py check some_image.jpg [more.jpg | folder ...]
Live:     python bottle.py live [camera_index]   (q to quit)
GUI:      python bottle.py gui     (camera + ML verdict + full ESP32 plant control panel)

ESP32 protocol (115200 baud, newline-terminated), see esp32/bottle_sorter:
    ESP32 -> PC: BOTTLE        conveyor stopped, bottle under camera
    PC -> ESP32: GOOD | BAD    verdict; ESP32 restarts the relay or kicks the servo first
"""
import sys
import time
from pathlib import Path

import torch
from PIL import Image
from torch import nn
from torchvision import datasets, models, transforms

DATA = "data"
MODEL = "bottle_model.pt"
THRESHOLD = 0.5  # min P(good) to let a bottle pass; raise it to be stricter
DETECT_CONF = 0.4  # min detector score to count something as a bottle; lower if bottles get missed
VOTE_FRAMES = 5  # frames averaged per bottle verdict
EPOCHS = 10
dev = "cuda" if torch.cuda.is_available() else "cpu"

norm = transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
train_tf = transforms.Compose([
    transforms.RandomResizedCrop(224, scale=(0.8, 1.0)),
    transforms.RandomHorizontalFlip(),
    transforms.ColorJitter(0.2, 0.2),
    transforms.ToTensor(), norm,
])
eval_tf = transforms.Compose([
    transforms.Resize(256), transforms.CenterCrop(224), transforms.ToTensor(), norm,
])


def build_model():
    m = models.resnet18(weights=models.ResNet18_Weights.DEFAULT)
    m.fc = nn.Linear(m.fc.in_features, 2)
    return m.to(dev)


def train():
    ds = datasets.ImageFolder(DATA, train_tf)
    assert set(ds.classes) == {"bad", "good"}, f"need data/good and data/bad, got {ds.classes}"
    n_val = max(1, len(ds) // 5)
    train_ds, val_ds = torch.utils.data.random_split(ds, [len(ds) - n_val, n_val])
    # ponytail: val split shares train augmentation; fine for a quick accuracy read
    tl = torch.utils.data.DataLoader(train_ds, batch_size=16, shuffle=True)
    vl = torch.utils.data.DataLoader(val_ds, batch_size=16)

    model = build_model()
    opt = torch.optim.Adam(model.parameters(), lr=1e-4)
    loss_fn = nn.CrossEntropyLoss()
    for ep in range(EPOCHS):
        model.train()
        for x, y in tl:
            opt.zero_grad()
            loss_fn(model(x.to(dev)), y.to(dev)).backward()
            opt.step()
        model.eval()
        with torch.no_grad():
            correct = sum((model(x.to(dev)).argmax(1).cpu() == y).sum().item() for x, y in vl)
        print(f"epoch {ep + 1}/{EPOCHS}  val acc {correct / n_val:.2%}")
    torch.save({"state": model.state_dict(), "classes": ds.classes}, MODEL)
    print(f"saved {MODEL}")


def load_classifier():
    ckpt = torch.load(MODEL, map_location=dev)
    model = build_model()
    model.load_state_dict(ckpt["state"])
    model.eval()
    return model, ckpt["classes"].index("good")


def check(paths):
    model, good_idx = load_classifier()

    files = []
    for p in map(Path, paths):
        files += sorted(f for f in p.iterdir() if f.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"}) if p.is_dir() else [p]

    for f in files:
        x = eval_tf(Image.open(f).convert("RGB")).unsqueeze(0).to(dev)
        with torch.no_grad():
            p_good = model(x).softmax(1)[0, good_idx].item()
        verdict = "OK - let it go" if p_good >= THRESHOLD else "REJECT - stop it"
        print(f"{f.name}: {verdict}  (good {p_good:.0%})")


def decide(votes):
    """votes: P(good) per frame, None where no bottle was seen. Nothing seen = reject."""
    seen = [v for v in votes if v is not None]
    return "GOOD" if seen and sum(seen) / len(seen) >= THRESHOLD else "BAD"


def load_all():
    from torchvision.models import detection
    # no model yet = capture-only mode: boxes shown, every bottle judged BAD
    model, good_idx = load_classifier() if Path(MODEL).exists() else (None, None)
    # COCO-pretrained detector finds bottles (COCO label 44), our model judges each one
    det = detection.ssdlite320_mobilenet_v3_large(
        weights=detection.SSDLite320_MobileNet_V3_Large_Weights.DEFAULT).to(dev).eval()
    return model, good_idx, det


def find_bottles(frame, model, good_idx, det):
    """frame: BGR image. Returns [((x1, y1, x2, y2), p_good), ...]; p_good is None without a model."""
    import cv2
    rgb = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    with torch.no_grad():
        out = det([transforms.functional.to_tensor(rgb).to(dev)])[0]
    hits = []
    for box, label, score in zip(out["boxes"], out["labels"], out["scores"]):
        if label != 44 or score < DETECT_CONF:
            continue
        x1, y1, x2, y2 = map(int, box.tolist())
        if x2 - x1 < 10 or y2 - y1 < 10:
            continue
        if model is None:
            hits.append(((x1, y1, x2, y2), None))
            continue
        x = eval_tf(rgb.crop((x1, y1, x2, y2))).unsqueeze(0).to(dev)
        with torch.no_grad():
            hits.append(((x1, y1, x2, y2), model(x).softmax(1)[0, good_idx].item()))
    return hits


def biggest(hits):
    return max(hits, key=lambda h: (h[0][2] - h[0][0]) * (h[0][3] - h[0][1]), default=None)


def draw(frame, hits):
    import cv2
    for (x1, y1, x2, y2), p_good in hits:
        if p_good is None:
            color, text = (0, 200, 255), "bottle (no model)"
        else:
            good = p_good >= THRESHOLD
            color = (0, 200, 0) if good else (0, 0, 255)  # BGR
            text = f"{'GOOD' if good else 'BAD'} {p_good:.0%}"
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 3)
        cv2.putText(frame, text, (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)


def open_cam(i):
    import cv2
    return cv2.VideoCapture(i, cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY)


def live(cam=0):
    import cv2
    model, good_idx, det = load_all()
    cap = open_cam(cam)
    if not cap.isOpened():
        sys.exit(f"cannot open camera {cam}")
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        draw(frame, find_bottles(frame, model, good_idx, det))
        cv2.imshow("bottle check (q to quit)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
    cap.release()
    cv2.destroyAllWindows()


STATUS_KEYS = ("state=", "IR1 ", "belt=")  # the 3 lines of the ESP32 'status' reply


def serial_worker(st, inbox, outbox):
    """Owns the ESP32 port in its own thread, so a USB adapter hung by motor noise can't freeze the GUI.
    inbox gets ('line', text) / ('link', text, color); outbox holds lines to send. Reconnects by itself."""
    import serial

    ser, buf, last_status, port = None, b"", 0.0, None
    while True:
        st["beat"] = time.time()
        if st["port"] != port:  # port picked or changed in the GUI
            if ser:
                ser.close()
            ser, port = None, st["port"]
        if port and not ser:
            try:
                ser = serial.Serial()
                ser.port, ser.baudrate, ser.timeout, ser.write_timeout = port, 115200, 0, 0.5
                ser.dtr = ser.rts = False  # don't reset the ESP32 when (re)connecting mid-cycle
                ser.open()
                buf = b""
                inbox.put(("link", f"connected {port}", "green"))
            except serial.SerialException:
                ser = None
                inbox.put(("link", f"retrying {port} (lost {st['lost']}x)", "orange"))
                time.sleep(1)
                continue
        if not ser:
            time.sleep(0.1)
            continue
        try:
            buf += ser.read(4096)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                inbox.put(("line", raw.decode(errors="replace").rstrip()))
            while not outbox.empty():
                ser.write(f"{outbox.get()}\n".encode())
            if time.time() - last_status > 0.5:
                last_status = time.time()
                ser.write(b"status\n")
        except (serial.SerialException, OSError) as e:
            st["lost"] += 1
            inbox.put(("line", f"-- link lost: {e}"))
            inbox.put(("link", "link lost, reconnecting", "red"))
            try:
                ser.close()
            except Exception:
                pass
            ser = None
            time.sleep(0.5)
        time.sleep(0.02)


def gui():
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk
    import cv2
    from serial.tools import list_ports
    from PIL import ImageTk

    model, good_idx, det = load_all()
    st = {"cap": None, "port": None, "lost": 0, "beat": time.time(), "votes": None, "good": 0, "bad": 0}
    inbox, outbox = queue.Queue(), queue.Queue()
    threading.Thread(target=serial_worker, args=(st, inbox, outbox), daemon=True).start()

    root = tk.Tk()
    root.title("Bottle plant")
    bar = ttk.Frame(root, padding=6)
    bar.pack(fill="x")
    ttk.Label(bar, text="Camera").pack(side="left")
    cam_box = ttk.Combobox(bar, width=6, state="readonly")
    cam_box.pack(side="left", padx=4)
    ttk.Label(bar, text="ESP32 port").pack(side="left", padx=(12, 0))
    port_box = ttk.Combobox(bar, width=10, state="readonly")
    port_box.pack(side="left", padx=4)
    link = tk.StringVar(value="not connected")
    link_lbl = tk.Label(bar, textvariable=link, fg="gray")

    body = ttk.Frame(root)
    body.pack(fill="both", expand=True)
    left = ttk.Frame(body)
    left.pack(side="left", fill="y", padx=6)
    right = ttk.Frame(body)
    right.pack(side="left", fill="both", expand=True)

    # --- left: camera + ML verdict ---
    video = ttk.Label(left)
    video.pack()
    status = tk.StringVar(value="Pick a camera and the ESP32 port")
    ttk.Label(left, textvariable=status, font=("Segoe UI", 14), padding=6).pack()
    counts = tk.StringVar(value="Good 0   Bad 0")
    ttk.Label(left, textvariable=counts, font=("Segoe UI", 12)).pack(pady=(0, 6))

    # --- right: plant panel ---
    plant = tk.StringVar(value="-")
    tk.Label(right, textvariable=plant, font=("Consolas", 10), justify="left", anchor="w",
             bg="#111", fg="#0f0", padx=8, pady=6).pack(fill="x", padx=6)

    vf = ttk.LabelFrame(right, text="Camera verdict", padding=6)
    vf.pack(fill="x", padx=6, pady=4)
    ask = tk.StringVar(value="-")
    ask_lbl = tk.Label(vf, textvariable=ask, font=("Segoe UI", 12, "bold"), width=16)
    ask_lbl.pack(side="left")
    tk.Button(vf, text="GOOD", bg="#2a2", fg="white", width=7, font=("Segoe UI", 11, "bold"),
              command=lambda: send_verdict("GOOD")).pack(side="left", padx=3)
    tk.Button(vf, text="BAD", bg="#c33", fg="white", width=7, font=("Segoe UI", 11, "bold"),
              command=lambda: send_verdict("BAD")).pack(side="left", padx=3)
    mode = tk.StringVar(value="ml")
    for v, t in (("ml", "Camera ML"), ("ask", "Ask me"), ("GOOD", "Auto GOOD"), ("BAD", "Auto BAD")):
        ttk.Radiobutton(vf, text=t, value=v, variable=mode).pack(side="left", padx=3)

    def row(title):
        f = ttk.LabelFrame(right, text=title, padding=4)
        f.pack(fill="x", padx=6, pady=2)
        return f

    def btn(parent, text, cmd, **kw):
        tk.Button(parent, text=text, command=lambda: send(cmd), **kw).pack(side="left", padx=2)

    r = row("Run (Esc = STOP)")
    btn(r, "STOP", "stop", bg="#c33", fg="white", font=("Segoe UI", 11, "bold"), width=8)
    for c in ("start", "home", "collect", "filltest", "flowreset", "get", "help"):
        btn(r, c, c)
    r = row("Stepper jog (- = collect, + = home)")
    for n in (-1000, -100, -10, 10, 100, 1000):
        btn(r, f"{n:+}", f"jog {n}", width=6)
    for c in ("setfill", "setcap", "setrelease"):
        btn(r, c, c)
    r = row("Relays")
    for k in ("belt", "water", "cap"):
        btn(r, f"{k} ON", f"relay {k} 1")
        btn(r, f"{k} OFF", f"relay {k} 0")
    r = row("Servos (0 clamp, 1 cap, 2 reject)")
    for i in range(3):
        sc = tk.Scale(r, from_=0, to=180, orient="horizontal", length=140, label=str(i))
        sc.pack(side="left", padx=4)
        sc.bind("<ButtonRelease-1>", lambda e, i=i, sc=sc: send(f"servo {i} {sc.get()}"))
    r = row("Any command (e.g. set stepUs 330)")
    cmd = ttk.Entry(r, width=50)
    cmd.pack(side="left", padx=2)
    cmd.bind("<Return>", lambda e: (send(cmd.get()), cmd.delete(0, "end")))
    log = tk.Text(right, height=12, font=("Consolas", 9))
    log.pack(fill="both", expand=True, padx=6, pady=6)

    def note(msg):
        log.insert("end", f"{time.strftime('%H:%M:%S')} {msg}\n")
        log.see("end")

    def send(line):
        if line:
            note(f">> {line}")
            outbox.put(line)

    def send_verdict(verdict):
        st["votes"] = None
        st[verdict.lower()] += 1
        counts.set(f"Good {st['good']}   Bad {st['bad']}")
        status.set(f"{verdict} - " + ("let it go" if verdict == "GOOD" else "rejecting"))
        ask.set(f"sent {verdict}")
        ask_lbl.config(bg=root.cget("bg"))
        send(verdict)

    plant_lines = {}

    def handle(line):
        key = next((k for k in STATUS_KEYS if line.startswith(k)), None)
        if key:
            plant_lines[key] = line
            plant.set("\n".join(plant_lines.get(k, "") for k in STATUS_KEYS))
            return
        if line:
            note(line)
        if line == "BOTTLE":
            m = mode.get()
            if m == "ml":
                st["votes"] = []
                status.set("Bottle arrived - checking...")
            elif m == "ask":
                ask.set("BOTTLE - answer!")
                ask_lbl.config(bg="yellow")
            else:
                send_verdict(m)

    def refresh():
        cams = []
        for i in range(6):  # ponytail: probes indices 0-5 only, raise if more cameras
            c = open_cam(i)
            if c.isOpened():
                cams.append(str(i))
            c.release()
        cam_box["values"] = cams
        port_box["values"] = [p.device for p in list_ports.comports()]

    def pick_cam(_=None):
        if st["cap"]:
            st["cap"].release()
        st["cap"] = open_cam(int(cam_box.get()))
        status.set(f"Camera {cam_box.get()} " + ("open" if st["cap"].isOpened() else "FAILED to open"))

    def pick_port(_=None):
        st["port"] = port_box.get()

    def tick():
        while not inbox.empty():
            msg = inbox.get()
            if msg[0] == "line":
                handle(msg[1])
            else:
                link.set(msg[1])
                link_lbl.config(fg=msg[2])
        if st["port"] and time.time() - st["beat"] > 3:  # worker blocked inside a serial call
            link.set("USB STUCK - unplug/replug the ESP32 USB")
            link_lbl.config(fg="red")
        cap = st["cap"]
        ok, frame = cap.read() if cap and cap.isOpened() else (False, None)
        if ok:
            hits = find_bottles(frame, model, good_idx, det)
            st["raw"], st["hits"] = frame.copy(), hits  # unboxed copy for the save buttons
            draw(frame, hits)
            if st["votes"] is not None:
                big = biggest(hits)
                st["votes"].append(big[1] if big else None)
                if len(st["votes"]) >= VOTE_FRAMES:
                    send_verdict(decide(st["votes"]))
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            img.thumbnail((640, 480))
            video.imgtk = ImageTk.PhotoImage(img)  # keep a ref or tk drops the image
            video.configure(image=video.imgtk)
        elif st["votes"] is not None:
            send_verdict("BAD")  # no camera = can't verify = reject
        root.after(10, tick)

    def save(label):
        big = biggest(st.get("hits", []))
        if not big:
            status.set("No bottle in view - nothing saved")
            return
        x1, y1, x2, y2 = big[0]
        out = Path(DATA, label)
        out.mkdir(parents=True, exist_ok=True)
        name = out / f"{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 10**6}.jpg"
        cv2.imwrite(str(name), st["raw"][y1:y2, x1:x2])
        status.set(f"Saved {label}: {len(list(out.glob('*.jpg')))} photos in {out}")

    ttk.Button(bar, text="Refresh", command=refresh).pack(side="left", padx=8)
    link_lbl.pack(side="left", padx=8)
    ttk.Button(bar, text="Save GOOD", command=lambda: save("good")).pack(side="right", padx=4)
    ttk.Button(bar, text="Save BAD", command=lambda: save("bad")).pack(side="right", padx=4)
    root.bind("g", lambda e: save("good") if e.widget is not cmd else None)  # hold key to grab many angles fast
    root.bind("b", lambda e: save("bad") if e.widget is not cmd else None)
    root.bind("<Escape>", lambda e: send("stop"))
    if model is None:
        status.set("No model yet - save GOOD/BAD photos, then train")

    cam_box.bind("<<ComboboxSelected>>", pick_cam)
    port_box.bind("<<ComboboxSelected>>", pick_port)
    refresh()
    tick()
    root.mainloop()
    if st["cap"]:
        st["cap"].release()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "train":
        train()
    elif len(sys.argv) >= 3 and sys.argv[1] == "check":
        check(sys.argv[2:])
    elif len(sys.argv) >= 2 and sys.argv[1] == "live":
        live(int(sys.argv[2]) if len(sys.argv) >= 3 else 0)
    elif len(sys.argv) >= 2 and sys.argv[1] == "gui":
        gui()
    elif len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        assert decide([]) == "BAD" and decide([None, None]) == "BAD"
        assert decide([0.9, None, 0.8]) == "GOOD" and decide([0.9, 0.1, 0.2]) == "BAD"
        print("ok")
    else:
        print(__doc__)

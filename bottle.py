"""Good/bad bottle classifier.

Put images in:
    data/good/*.jpg
    data/bad/*.jpg

Train:    python bottle.py train
Predict:  python bottle.py check some_image.jpg [more.jpg | folder ...]
Live:     python bottle.py live [camera_index]   (q to quit)
GUI:      python bottle.py gui     (camera + ESP32 serial port picker, drives the sorter)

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


def gui():
    import tkinter as tk
    from tkinter import ttk
    import cv2
    import serial
    from serial.tools import list_ports
    from PIL import ImageTk

    model, good_idx, det = load_all()
    st = {"cap": None, "ser": None, "buf": b"", "votes": None, "good": 0, "bad": 0}

    root = tk.Tk()
    root.title("Bottle sorter")
    bar = ttk.Frame(root, padding=6)
    bar.pack(fill="x")
    ttk.Label(bar, text="Camera").pack(side="left")
    cam_box = ttk.Combobox(bar, width=6, state="readonly")
    cam_box.pack(side="left", padx=4)
    ttk.Label(bar, text="ESP32 port").pack(side="left", padx=(12, 0))
    port_box = ttk.Combobox(bar, width=10, state="readonly")
    port_box.pack(side="left", padx=4)
    video = ttk.Label(root)
    video.pack()
    status = tk.StringVar(value="Pick a camera and the ESP32 port")
    ttk.Label(root, textvariable=status, font=("Segoe UI", 14), padding=6).pack()
    counts = tk.StringVar(value="Good 0   Bad 0")
    ttk.Label(root, textvariable=counts, font=("Segoe UI", 12)).pack(pady=(0, 6))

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
        if st["ser"]:
            st["ser"].close()
            st["ser"] = None
        try:
            st["ser"] = serial.Serial(port_box.get(), 115200, timeout=0)
            status.set(f"ESP32 on {port_box.get()} - waiting for bottles")
        except serial.SerialException as e:
            status.set(f"Port error: {e}")

    def send(verdict):
        st[verdict.lower()] += 1
        counts.set(f"Good {st['good']}   Bad {st['bad']}")
        status.set(f"{verdict} - " + ("let it go" if verdict == "GOOD" else "rejecting"))
        try:
            st["ser"].write(f"{verdict}\n".encode())
        except (serial.SerialException, AttributeError):
            status.set(f"{verdict} - but ESP32 not connected")

    def poll_serial():
        ser = st["ser"]
        if not ser:
            return
        try:
            if ser.in_waiting:
                st["buf"] += ser.read(ser.in_waiting)
        except serial.SerialException:
            st["ser"] = None
            status.set("ESP32 disconnected")
            return
        while b"\n" in st["buf"]:
            line, st["buf"] = st["buf"].split(b"\n", 1)
            if line.strip() == b"BOTTLE":  # anything else is ESP32 boot noise
                st["votes"] = []
                status.set("Bottle arrived - checking...")

    def tick():
        poll_serial()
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
                    send(decide(st["votes"]))
                    st["votes"] = None
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            img.thumbnail((800, 600))
            video.imgtk = ImageTk.PhotoImage(img)  # keep a ref or tk drops the image
            video.configure(image=video.imgtk)
        elif st["votes"] is not None:
            send("BAD")  # no camera = can't verify = reject
            st["votes"] = None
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

    ttk.Button(bar, text="Save GOOD", command=lambda: save("good")).pack(side="right", padx=4)
    ttk.Button(bar, text="Save BAD", command=lambda: save("bad")).pack(side="right", padx=4)
    root.bind("g", lambda e: save("good"))  # hold key to grab many angles fast
    root.bind("b", lambda e: save("bad"))
    if model is None:
        status.set("No model yet - save GOOD/BAD photos, then train")

    cam_box.bind("<<ComboboxSelected>>", pick_cam)
    port_box.bind("<<ComboboxSelected>>", pick_port)
    ttk.Button(bar, text="Refresh", command=refresh).pack(side="left", padx=8)
    refresh()
    tick()
    root.mainloop()
    if st["cap"]:
        st["cap"].release()
    if st["ser"]:
        st["ser"].close()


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

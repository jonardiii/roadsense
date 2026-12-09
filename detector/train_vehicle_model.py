"""Train the vehicle detector.

   python train_vehicle_model.py --data data/vehicles/data.yaml
   python train_vehicle_model.py --data data/vehicles_v4/data.yaml --model models/vehicle_v3.pt --epochs 40 \
          --name vehicle_v4 --out models/vehicle_v4.pt --compare models/vehicle_v3.pt
   python train_vehicle_model.py --data data/vehicles_v4/data.yaml --name vehicle_v4 --out models/vehicle_v4.pt --resume
          (carries on a training that was stopped: power cut, out of memory, the laptop restarted)

Needs a GPU for sensible speed. On an RTX 4050 (6 GB) a few hundred to a few thousand images take
roughly half an hour to two hours. The best model is copied to models/vehicle.pt and its measured
accuracy on the validation images is printed: report those numbers in Chapter 4.
"""
import argparse
import os
import shutil


def gpu_room(device):
    """Stop before training when something else holds the graphics card's memory (the detector, another training,
    a Python window left open): training then fails at once with "CUDA error: out of memory"."""
    try:
        import torch
        if device == "cpu" or not torch.cuda.is_available():
            return
        free, total = torch.cuda.mem_get_info()
    except Exception:  # noqa: BLE001 - no answer: let the training find out
        return
    print(f"Graphics card memory free: {free / 2**30:.1f} of {total / 2**30:.1f} GB")
    if free < 2.5 * 2**30:
        raise SystemExit(
            "Too little graphics card memory is free to train. Something else is using the card:\n"
            "  - the detector (stop it: stop_roadsense.bat, or close its window)\n"
            "  - another training or Python window still open\n"
            "Run  nvidia-smi  to see which programs hold it, close them, and start the training again.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="data.yaml from prepare_vehicles.py")
    ap.add_argument("--model", default="yolo11s.pt", help="starting weights (yolo11n.pt is smaller and faster)")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--batch", type=int, default=-1, help="-1 picks the largest that fits in GPU memory")
    ap.add_argument("--device", default="0", help='"0" for the first GPU, "cpu" for no GPU')
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--out", default="models/vehicle.pt")
    ap.add_argument("--name", default="vehicle", help="folder under runs/ for this training (a new name keeps the old one)")
    ap.add_argument("--resume", action="store_true", help="carry on the stopped training in runs/<name>")
    ap.add_argument("--compare", default="", help="an older model to test on the same validation pictures, e.g. "
                                                  "models/vehicle_v3.pt: both results are printed side by side")
    args = ap.parse_args()

    from ultralytics import YOLO

    if os.path.abspath(args.out) == os.path.abspath(args.compare or "-"):
        raise SystemExit("--out is the model you compare with: give the new model another name (e.g. vehicle_v4.pt).")
    gpu_room(args.device)
    if args.resume:
        # (newer Ultralytics puts the training under runs/detect/runs/<name>)
        tries = [os.path.join(*p, args.name, "weights", "last.pt") for p in (("runs",), ("runs", "detect", "runs"),
                                                                           ("runs", "detect"))]
        last = next((t for t in tries if os.path.exists(t)), None)
        if not last:
            raise SystemExit("Nothing to carry on: no last.pt in " + " or ".join(tries))
        model = YOLO(last)
        model.train(resume=True)
    else:
        model = YOLO(args.model)
        model.train(data=args.data, epochs=args.epochs, imgsz=args.imgsz, batch=args.batch,
                    device=args.device, workers=args.workers, patience=20, project="runs", name=args.name,
                    exist_ok=True, plots=True)
    best = str(model.trainer.best)   # Ultralytics says where it saved the best model
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    shutil.copy2(best, args.out)

    def report(path, title):
        metrics = YOLO(path).val(data=args.data, imgsz=args.imgsz, device=args.device, workers=args.workers,
                                 plots=False, verbose=False)
        box = metrics.box
        names = metrics.names
        return title, [box.mp, box.mr, box.map50, box.map], \
            ", ".join(f"{names[int(c)]} {v:.2f}" for c, v in zip(metrics.ap_class_index, box.ap50))

    rows = [report(args.out, os.path.basename(args.out))]
    if args.compare:
        rows.append(report(args.compare, os.path.basename(args.compare)))
    print("\nVehicle detector results on the same validation images")
    print(f"  {'model':22}{'precision':>10}{'recall':>9}{'mAP@0.5':>10}{'mAP@0.5:95':>12}")
    for title, v, _per in rows:
        print(f"  {title:22}{v[0]:>10.3f}{v[1]:>9.3f}{v[2]:>10.3f}{v[3]:>12.3f}")
    for title, _v, per in rows:
        print(f"  per class mAP@0.5, {title}: {per}")
    print(f"\nSaved the model to {args.out}. In detector_config.json set \"model\": \"{args.out}\" and \"vehicle_classes\": [].")


if __name__ == "__main__":
    main()

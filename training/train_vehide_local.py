"""Train the VehiDE YOLO-seg damage model on a local GPU (local twin of vehide_train.ipynb).

Same conversion, hyper-parameters and `vision_metrics.json` shape as the Colab notebook, so
both paths produce comparable results. Differences: images are hard-linked (Windows symlinks
need admin rights), images can be cached in RAM, and a wall-clock budget caps training.

    python -I training/train_vehide_local.py all          # convert + train + evaluate + export
    python -I training/train_vehide_local.py convert|train|evaluate

Inputs : data/vehide/raw/ (Kaggle download, gitignored)
Outputs: models/vehide-best.pt (gitignored), models/runs/ (gitignored),
         results/vision_metrics.json, results/plots/vision-*.png
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "vehide" / "raw"
YOLO_DIR = ROOT / "data" / "vehide" / "yolo"
RUNS = ROOT / "models" / "runs"
WEIGHTS_OUT = ROOT / "models" / "vehide-best.pt"
METRICS_OUT = ROOT / "results" / "vision_metrics.json"
PLOTS_OUT = ROOT / "results" / "plots"

SEED = 42
MODEL = "yolov8n-seg.pt"
EPOCHS = 25
IMGSZ = 640
BATCH = 16
PATIENCE = 15
WORKERS = 6
KAGGLE_DATASET = "hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection"
IMG_EXT = {".jpg", ".jpeg", ".png"}
RUN_NAME = f"{Path(MODEL).stem}-e{EPOCHS}-s{SEED}-local"
N_SAMPLE_PREDICTIONS = 8


# --------------------------------------------------------------------- conversion


def iter_records(data: Any) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """(image file name, regions) for every annotated image, VehiDE or standard VIA layout."""
    if isinstance(data, dict) and "_via_img_metadata" in data:
        data = data["_via_img_metadata"]
    pairs = data.items() if isinstance(data, dict) else enumerate(data)
    for key, record in pairs:
        name = record.get("name") or record.get("filename") or str(key)
        regions = record.get("regions") or []
        if isinstance(regions, dict):
            regions = list(regions.values())
        yield name, regions


def region_polygon(region: dict[str, Any]) -> tuple[list[float], list[float], str | None]:
    if "all_x" in region:
        return region["all_x"], region["all_y"], region.get("class")
    shape = region.get("shape_attributes", {})
    attrs = region.get("region_attributes", {})
    cls = attrs.get("class") or attrs.get("name") or next(iter(attrs.values()), None)
    return shape.get("all_points_x", []), shape.get("all_points_y", []), cls


def _clip01(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _find_annotations(split_word: str) -> Path:
    matches = sorted(p for p in RAW.rglob("*.json") if split_word in p.name.lower())
    if not matches:
        raise SystemExit(f"no annotation JSON with '{split_word}' under {RAW}")
    return matches[0]


def _link(source: Path, target: Path) -> None:
    """Hard link (no admin rights needed, no extra disk); copy across volumes."""
    if target.exists():
        return
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _convert_split(
    data: Any, split: str, class_id: dict[str, int], image_index: dict[str, Path]
) -> tuple[dict[str, int], dict[str, int]]:
    from PIL import Image

    image_dir, label_dir = YOLO_DIR / "images" / split, YOLO_DIR / "labels" / split
    image_dir.mkdir(parents=True, exist_ok=True)
    label_dir.mkdir(parents=True, exist_ok=True)
    stats: Counter[str] = Counter()
    per_class: Counter[str] = Counter()
    for name, regions in iter_records(data):
        source = image_index.get(Path(name).name)
        if source is None:
            stats["missing_image"] += 1
            continue
        with Image.open(source) as image:
            width, height = image.size
        lines = []
        for region in regions:
            xs, ys, cls = region_polygon(region)
            if cls not in class_id:
                stats["unknown_class"] += 1
                continue
            if len(xs) < 3 or len(xs) != len(ys):
                stats["degenerate_polygon"] += 1
                continue
            points = " ".join(
                f"{_clip01(x / width):.6f} {_clip01(y / height):.6f}"
                for x, y in zip(xs, ys, strict=True)
            )
            lines.append(f"{class_id[cls]} {points}")
            per_class[cls] += 1
        _link(source, image_dir / source.name)
        (label_dir / f"{source.stem}.txt").write_text("\n".join(lines), encoding="utf-8")
        stats["images"] += 1
        stats["instances"] += len(lines)
    return dict(stats), dict(per_class)


def convert() -> dict[str, Any]:
    """VIA polygons -> YOLO-seg labels. Classes come from the train split, sorted."""
    import yaml

    raw_train = json.loads(_find_annotations("train").read_text(encoding="utf-8"))
    raw_val = json.loads(_find_annotations("val").read_text(encoding="utf-8"))
    image_index = {p.name: p for p in RAW.rglob("*") if p.suffix.lower() in IMG_EXT}
    classes = sorted(
        {
            c
            for _, regions in iter_records(raw_train)
            for r in regions
            if (c := region_polygon(r)[2])
        }
    )
    class_id = {name: i for i, name in enumerate(classes)}
    train_stats, train_per_class = _convert_split(raw_train, "train", class_id, image_index)
    val_stats, val_per_class = _convert_split(raw_val, "val", class_id, image_index)
    data_yaml = {
        "path": str(YOLO_DIR),
        "train": "images/train",
        "val": "images/val",
        "names": dict(enumerate(classes)),
    }
    (YOLO_DIR / "data.yaml").write_text(yaml.safe_dump(data_yaml, allow_unicode=True), "utf-8")
    summary = {
        "classes": classes,
        "images_found": len(image_index),
        "train": {"stats": train_stats, "instances_per_class": train_per_class},
        "val": {"stats": val_stats, "instances_per_class": val_per_class},
    }
    (YOLO_DIR / "conversion.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "classes"}, indent=2))
    print("classes:", classes)
    return summary


# ------------------------------------------------------------------------ training


def train(time_hours: float | None, cache: str) -> None:
    """Resumes from last.pt when a previous run was interrupted."""
    from ultralytics import YOLO

    last = RUNS / RUN_NAME / "weights" / "last.pt"
    started = time.time()
    if last.exists():
        print("resuming from", last)
        YOLO(str(last)).train(resume=True)
    else:
        options: dict[str, Any] = {
            "data": str(YOLO_DIR / "data.yaml"),
            "epochs": EPOCHS,
            "imgsz": IMGSZ,
            "batch": BATCH,
            "seed": SEED,
            "deterministic": True,
            "patience": PATIENCE,
            "workers": WORKERS,
            "cache": cache if cache != "none" else False,
            "project": str(RUNS),
            "name": RUN_NAME,
            "exist_ok": True,
            "plots": True,
        }
        if time_hours:
            options["time"] = time_hours  # Ultralytics: wall-clock cap, overrides epochs
        YOLO(str(ROOT / "models" / MODEL)).train(**options)
    minutes = round((time.time() - started) / 60, 1)
    (RUNS / RUN_NAME / "train_minutes.txt").write_text(str(minutes), encoding="utf-8")
    print("training minutes:", minutes)


# ---------------------------------------------------------------------- evaluation


def _overall(m: Any) -> dict[str, float]:
    return {
        "precision": float(m.mp),
        "recall": float(m.mr),
        "map50": float(m.map50),
        "map50_95": float(m.map),
    }


def _per_class(m: Any, names: dict[int, str]) -> dict[str, dict[str, float]]:
    return {
        names[int(c)]: {"map50": float(m.ap50[i]), "map50_95": float(m.ap[i])}
        for i, c in enumerate(m.ap_class_index)
    }


def evaluate() -> dict[str, Any]:
    """Val-split metrics -> results/vision_metrics.json; best.pt -> models/vehide-best.pt."""
    import torch
    import ultralytics
    from ultralytics import YOLO

    best_path = RUNS / RUN_NAME / "weights" / "best.pt"
    best = YOLO(str(best_path))
    names = best.names
    metrics = best.val(
        data=str(YOLO_DIR / "data.yaml"),
        split="val",
        imgsz=IMGSZ,
        batch=BATCH,
        plots=True,
        project=str(RUNS),
        name=f"{RUN_NAME}-val",
        exist_ok=True,
    )
    conversion = json.loads((YOLO_DIR / "conversion.json").read_text(encoding="utf-8"))
    minutes_file = RUNS / RUN_NAME / "train_minutes.txt"
    result = {
        "model": MODEL,
        "run": RUN_NAME,
        "trained_on": f"local GPU: {torch.cuda.get_device_name(0)}"
        if torch.cuda.is_available()
        else "local CPU",
        "epochs_configured": EPOCHS,
        "epochs_completed": _epochs_completed(),
        "imgsz": IMGSZ,
        "batch": BATCH,
        "seed": SEED,
        "ultralytics_version": ultralytics.__version__,
        "torch_version": torch.__version__,
        "dataset": {
            "source": f"kaggle:{KAGGLE_DATASET}",
            "license": "Apache-2.0",
            "classes": list(names.values()),
            "train": conversion["train"],
            "val": conversion["val"],
        },
        "split_evaluated": "val",
        "overall": {"box": _overall(metrics.box), "mask": _overall(metrics.seg)},
        "per_class": {
            "box": _per_class(metrics.box, names),
            "mask": _per_class(metrics.seg, names),
        },
        "confusion_matrix": {
            "labels": [names[i] for i in sorted(names)] + ["background"],
            "matrix": metrics.confusion_matrix.matrix.tolist(),
            "note": "rows = predicted, columns = true (Ultralytics convention)",
        },
        "speed_ms_per_image": {k: float(v) for k, v in metrics.speed.items()},
        "train_minutes": float(minutes_file.read_text()) if minutes_file.exists() else None,
    }
    METRICS_OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    shutil.copyfile(best_path, WEIGHTS_OUT)
    _export_plots(Path(metrics.save_dir), best)
    print(json.dumps(result["overall"], indent=2))
    print(f"saved {METRICS_OUT} and {WEIGHTS_OUT} ({WEIGHTS_OUT.stat().st_size / 1e6:.1f} MB)")
    return result


def _epochs_completed() -> int | None:
    results_csv = RUNS / RUN_NAME / "results.csv"
    if not results_csv.exists():
        return None
    return max(0, len(results_csv.read_text(encoding="utf-8").strip().splitlines()) - 1)


def _export_plots(val_dir: Path, best: Any) -> None:
    """Small PNGs for the report: confusion matrix, mask PR curve, sample predictions."""
    PLOTS_OUT.mkdir(parents=True, exist_ok=True)
    for source, target in (
        ("confusion_matrix_normalized.png", "vision-confusion-matrix.png"),
        ("MaskPR_curve.png", "vision-mask-pr-curve.png"),
    ):
        if (val_dir / source).exists():
            shutil.copyfile(val_dir / source, PLOTS_OUT / target)
    _sample_predictions(best)


def _sample_predictions(best: Any) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    val_images = sorted((YOLO_DIR / "images" / "val").iterdir())
    picked = random.Random(SEED).sample(val_images, min(N_SAMPLE_PREDICTIONS, len(val_images)))
    predictions = best.predict([str(p) for p in picked], imgsz=IMGSZ, conf=0.25, verbose=False)
    fig, axes = plt.subplots(2, (len(picked) + 1) // 2, figsize=(20, 9))
    for axis, result, path in zip(axes.flat, predictions, picked, strict=False):
        axis.imshow(result.plot()[..., ::-1])
        axis.set_title(path.name, fontsize=8)
        axis.axis("off")
    plt.tight_layout()
    # Real photos with readable licence plates: gitignored, for local review only.
    fig.savefig(PLOTS_OUT / "vision-sample-predictions.png", dpi=80)
    plt.close(fig)


# ---------------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["all", "convert", "train", "evaluate"])
    parser.add_argument("--time-hours", type=float, default=None, help="wall-clock training cap")
    parser.add_argument("--cache", choices=["ram", "disk", "none"], default="ram")
    args = parser.parse_args()
    if args.step in ("all", "convert"):
        convert()
    if args.step in ("all", "train"):
        train(args.time_hours, args.cache)
    if args.step in ("all", "evaluate"):
        evaluate()


if __name__ == "__main__":  # required on Windows: dataloader workers re-import this module
    main()

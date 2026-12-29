"""What this computer can run, and how many applications it should fill at once.

The rules below are a starting point. They were only measured on one machine (M5 Max, 128 GB), so they are kept
deliberately cautious and every number can be changed in the settings.
"""
import os, platform

from . import osutil

MODEL_GB = {"qwen3.5:9b": 8, "gpt-oss:20b": 14}  # memory a model needs while it answers, rounded up
DEFAULT_MODEL_GB = 14  # for a model we have not measured: assume a mid-sized one
WORKER_GB = 6  # one browser page, plus its share of the model's parallel slots
HARD_CEILING = 8


def detect():
    battery = osutil.battery()
    return {"chip": osutil.chip() or platform.processor() or platform.machine(), "cores": os.cpu_count() or 1, "ram_gb": osutil.ram_gb(),
            "battery_percent": battery and battery[0], "plugged_in": battery[1] if battery else True,
            "apple_silicon": osutil.MAC and platform.machine() == "arm64", "os": osutil.NAME}


def recommend(h=None, model_gb=None):
    """Which model and how many workers this machine should use, and why. `model_gb`: the size of the model you chose."""
    h = h or detect()
    ram = h["ram_gb"]
    notes = []
    if ram is None:
        return {"model": None, "workers": 2, "ceiling": 2, "notes": ["Could not read this computer's memory, so workers are limited to 2."]}
    if ram < 12:
        model, workers = None, 1
        notes.append("Less than 12 GB of memory is too little for the local models we tested. Use a cloud model.")
    else:
        model = "gpt-oss:20b" if ram >= 32 else "qwen3.5:9b"
        need = model_gb or MODEL_GB[model]
        workers = max(1, min(h["cores"] // 2, (ram - need) // WORKER_GB, HARD_CEILING))
        notes.append(f"{'Your model' if model_gb else model} needs about {need} GB, leaving room for {workers} worker{'s' if workers != 1 else ''}.")
    if not h["plugged_in"]:
        workers = min(workers, 2)
        notes.append("On battery: limited to 2 workers. Plug in for more.")
    if h["battery_percent"] is not None and h["battery_percent"] < 20 and not h["plugged_in"]:
        notes.append("Battery is below 20%. Plug in before a long run.")
    return {"model": model, "workers": workers, "ceiling": workers, "notes": notes}


def cap(model_gb=None):
    """The most workers a run may use on this machine."""
    return recommend(model_gb=model_gb)["ceiling"]

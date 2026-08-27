#!/usr/bin/env python3
"""Hardware-free smoke test for the JPA autoOP environment.

The measurement notebook (``JPA_NA_OPT_TEX_annotated.ipynb``) drives real lab
instruments through the proprietary ``quark``/``qulab`` stack, which is only
reachable on the lab intranet. This script exercises every part of the pipeline
that does *not* need hardware, using the exact utility functions and optimizer
from the notebook, so the development environment can be verified anywhere.

It:
  1. imports the full scientific stack,
  2. reproduces the notebook's core utility functions and config,
  3. renders the JPA test-circuit diagram,
  4. runs the ``NgOpt`` (nevergrad) optimizer against a synthetic JPA SNR model
     that stands in for the physical measurement, and
  5. writes figures to ``artifacts/`` and prints a summary.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from typing import Any, Sequence, Union

import matplotlib

matplotlib.use("Agg")  # headless rendering

import matplotlib.patches as mp
import matplotlib.pyplot as plt
import nevergrad as ng
import numpy as np
from scipy.optimize import OptimizeResult

OUT = Path(__file__).resolve().parent.parent / "artifacts"
OUT.mkdir(exist_ok=True)


# ---------------------------------------------------------------------------
# Core utility functions (verbatim from notebook cell 5, hardware-free subset)
# ---------------------------------------------------------------------------
def extent(A, B):
    da, db = (A[1] - A[0]) / 2, (B[1] - B[0]) / 2
    return A[0] - da, A[-1] + da, B[0] - db, B[-1] + db


def get_norm(x):
    return (x - x.min()) / (x.max() - x.min()) * 0.9 + 0.05


def from_s_get_logabs_db(s):
    return 20 * np.log10(np.abs(s))


# ---------------------------------------------------------------------------
# Test configuration (trimmed from notebook cell 25)
# ---------------------------------------------------------------------------
JPA_var_config = {
    "jpa_name": "JPA20240105_3R_53",
    "wiring": {
        "att": {
            "Input line": [40, 0, 0, 20, 0, None],
            "Output line": [None, None, None, 0, 0, None],
            "Pump line": [None, 0, 0, 20, 0, None],
        },
        "input_line_filter": "LPF(8G)+CR110",
        "device_model": {
            "VNA": "Ceyear 3674E",
            "DC Source": "Rigol DG1062Z",
            "MW Source": "Keysight N5183B",
            "DR": "ZL 400",
        },
    },
    "opt_params": {
        "mw_frequency": {"pattern": "add", "init": 13.971e9, "low": -5e6, "high": 5e6,
                          "label": "MW Frequency (Hz)"},
        "mw_power": {"pattern": "add", "init": -2.46, "low": -0.5, "high": 0.5,
                      "label": "MW Power (dBm)"},
        "dc_bias": {"pattern": "add", "init": -0.073, "low": -0.01, "high": 0.01,
                     "label": "DC Bias (V)"},
    },
    "opt_config": {"method": "TwoPointsDE", "config": {"budget": 20}},
}


# ---------------------------------------------------------------------------
# nevergrad optimizer wrapper (verbatim from notebook cell 84)
# ---------------------------------------------------------------------------
@dataclass
class VarData:
    pattern: str = "mul"
    init: float = 1
    low: float = 0.9
    high: float = 1.1

    def get(self, key, default=None):
        return self.__getattribute__(key)


def init_variable(variable: "list[dict]") -> ng.p.Array:
    init, low, high = [], [], []
    for item in variable:
        init.append(item.get("init", 1))
        if item.get("pattern", "mul") in ["add"]:
            low.append(init[-1] + item.get("low", 0.9))
            high.append(init[-1] + item.get("high", 1.1))
        else:
            low.append(init[-1] * item.get("low", 0.9))
            high.append(init[-1] * item.get("high", 1.1))
    return ng.p.Array(init=init, lower=low, upper=high)


class NgOpt:
    def __init__(self, variable, config: dict = {}, **kw):
        self._catch, self._all_x, self._all_y = Queue(), [], []
        self.config = {"method": "TBPSA", "budget": 300}
        self.config.update(config)
        if not isinstance(variable, ng.p.Array):
            variable = init_variable(variable=variable)
        self.opt = getattr(ng.optimizers, self.config["method"])(
            variable, budget=self.config["budget"]
        )

    def ask(self):
        tmp = self.opt.ask()
        self._catch.put(tmp)
        return tmp.args[0]

    def tell(self, suggested: Sequence, value: Any):
        if not self._catch.empty():
            tmp = self._catch.get()
            self._all_x.append(tmp.args[0])
            self._all_y.append(value)
            self.opt.tell(tmp, value)

    def get_result(self, history: bool = False) -> OptimizeResult:
        ret = OptimizeResult({"x": self.opt.recommend().args[0]})
        if history:
            ret.x_iters = self._all_x
            ret.func_vals = self._all_y
        return ret


# ---------------------------------------------------------------------------
# Synthetic JPA SNR model (stands in for the real VNA measurement)
# ---------------------------------------------------------------------------
def synthetic_snr(mw_frequency, mw_power, dc_bias):
    """A smooth, single-peak surrogate for the measured weighted-SNR gain.

    Peaks near the notebook's expected optimum so the optimizer visibly climbs.
    """
    f0, p0, b0 = 13.9695e9, -2.3, -0.0715
    gain = (
        18.0
        * np.exp(-(((mw_frequency - f0) / 3e6) ** 2))
        * np.exp(-(((mw_power - p0) / 0.6) ** 2))
        * np.exp(-(((dc_bias - b0) / 0.012) ** 2))
    )
    return gain  # dB


def run_optimizer():
    opt = NgOpt(
        [VarData(*[v[s] for s in ["pattern", "init", "low", "high"]])
         for k, v in JPA_var_config["opt_params"].items()],
        JPA_var_config["opt_config"],
    )
    budget = JPA_var_config["opt_config"]["config"]["budget"]
    xs, ys = [], []
    best = -np.inf
    for _ in range(budget):
        x = opt.ask()
        y = synthetic_snr(*x)
        opt.tell(x, -y)  # optimizer minimizes, so feed -gain
        xs.append(np.asarray(x))
        best = max(best, y)
        ys.append(best)
    return np.array(xs), np.array(ys), opt


# ---------------------------------------------------------------------------
# Circuit diagram (verbatim geometry from notebook cell 27)
# ---------------------------------------------------------------------------
def draw_JPA_text_circuit():
    fig, ax = plt.subplots(figsize=[9, 2.5])
    ax.set_xticks([]); ax.set_yticks([])
    for i in ["top", "bottom", "left", "right"]:
        ax.spines[i].set_visible(False)

    line_pos = {"Input line": -0.4, "Output line": -0.15, "Pump line": 0.25}
    plates = [
        (0, 0, 0.01, 1, r"MC ($10~$mK)"),
        (0.4, 0, 0.01, 0.85, r"CP ($\sim100~$mK)"),
        (0.8, 0, 0.01, 1.05, r"Still ($\sim1~$K)"),
        (1.4, 0, 0.01, 1.1, r"PT2 ($4~$K)"),
        (2, 0, 0.01, 1.15, r"PT1 ($50~$K)"),
        (2.4, 0, 0.01, 1.2, r"RT ($300~$K)"),
    ]
    atts = JPA_var_config["wiring"]["att"]
    input_line_filter = JPA_var_config["wiring"]["input_line_filter"]
    models = JPA_var_config["wiring"]["device_model"]

    for i, item in enumerate(plates):
        x, y, w, h, s = item
        ax.add_patch(mp.FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                     boxstyle=f"Round,pad={w*0.3}", facecolor="gray", edgecolor="gray"))
        if i < 5:
            ax.text(x, y + h / 2 + w, s, ha="center", va="bottom")
        for k in line_pos:
            yy = line_pos[k]
            if atts[k][i] is not None:
                ww, hh, s = 0.06, 0.012, f"${atts[k][i]}~$dB"
                ax.add_patch(mp.FancyBboxPatch((x - ww * 1.2 - w * 0.8, yy - hh / 2), ww, hh,
                             boxstyle=f"Round,pad={ww*0.2}", facecolor="w", edgecolor="k", zorder=2))
                ax.text(x - ww * 0.2 - w * 0.8, yy + hh / 2 + ww * 0.4, s, ha="right", va="bottom")

    for k in [
        [[-0.75, -0.75, 3], [line_pos["Output line"]] + [line_pos["Input line"]] * 2],
        [[-0.75, -0.6, -0.6, -0.3, -0.3, 3],
         [line_pos["Output line"]] * 2 + [line_pos["Output line"] - 0.1] * 2 + [line_pos["Output line"]] * 2],
        [[-0.45, -0.45, 2.7], [line_pos["Output line"] - 0.1] + [line_pos["Pump line"]] * 2],
    ]:
        ax.plot(*k, "k-", lw=2, zorder=1)

    x, y, w, h = -0.3, line_pos["Input line"], 0.07, 0.07
    ax.add_patch(mp.FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                 boxstyle=f"Round,pad={h*0.3}", facecolor="w", edgecolor="k"))
    theta = np.linspace(0, 2 * np.pi, 101)
    for yy in [y + h * 0.43, y, y - h * 0.43]:
        ax.plot(theta / 2 / np.pi * w * 0.9 - w * 0.45 + x, np.sin(theta) * h * 0.12 + yy, "k-")
    ax.text(x, y - h * 1.1, input_line_filter, ha="center", va="top")

    x, y, w, h, s = 3.34, (line_pos["Input line"] + line_pos["Output line"]) / 2, 0.6, 0.3, "VNA\n" + models["VNA"]
    ax.add_patch(mp.FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                 boxstyle=f"Round,pad={w*0.1}", facecolor="w", edgecolor="k"))
    ax.text(x, y, s, ha="center", va="center")

    x, y, w, h, s = 3.34, line_pos["Pump line"] + 0.15, 0.6, 0.15, "DC Source\n" + models["DC Source"]
    ax.add_patch(mp.FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                 boxstyle=f"Round,pad={w*0.1}", facecolor="w", edgecolor="k"))
    ax.text(x, y, s, ha="center", va="center")

    x, y, w, h, s = 3.34, line_pos["Pump line"] - 0.15, 0.6, 0.15, "MW Source\n" + models["MW Source"]
    ax.add_patch(mp.FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                 boxstyle=f"Round,pad={w*0.1}", facecolor="w", edgecolor="k"))
    ax.text(x, y, s, ha="center", va="center")

    x, y, r = -0.45, line_pos["Pump line"], 0.1
    theta_list = np.array([90, 210, 330]) / 360 * np.pi * 2
    ax.add_patch(mp.Polygon([[x + r * np.cos(t), y + r * np.sin(t)] for t in theta_list],
                 closed=True, facecolor="w", edgecolor="k"))
    ax.text(x - r, y, "WJPA", ha="right", va="bottom")

    x, y, w, h, s = 0.85, 0, 3.1, 1.22, "DR " + models["DR"]
    ax.add_patch(mp.FancyBboxPatch((x - w / 2 - h * 0.05, y - h / 2), w, h,
                 boxstyle=f"Round,pad={h*0.05}", facecolor="w", edgecolor="k", zorder=-2))
    ax.text(x, y - h / 2 - h * 0.025, s, ha="center", va="bottom")

    ax.text(2.7, line_pos["Input line"] + 0.02, "Input line", ha="center", va="bottom")
    ax.text(2.7, line_pos["Output line"] + 0.02, "Output line", ha="center", va="bottom")
    ax.text(2.55, line_pos["Pump line"], "Pump\n\nline", ha="center", va="center")
    ax.axis("equal")
    fig.tight_layout(pad=0.05)
    return fig, ax


def main() -> int:
    print("=" * 70)
    print("JPA autoOP environment verification")
    print("=" * 70)
    print(f"python     : {sys.version.split()[0]}")
    print(f"numpy      : {np.__version__}")
    import scipy, matplotlib as mpl, pandas, seaborn
    print(f"scipy      : {scipy.__version__}")
    print(f"matplotlib : {mpl.__version__}")
    print(f"pandas     : {pandas.__version__}")
    print(f"seaborn    : {seaborn.__version__}")
    print(f"nevergrad  : {ng.__version__}")

    # 1) utility functions
    freqs = np.linspace(6e9, 8e9, 51)
    s = (np.hanning(51) * 2 + 0.1) * np.exp(1j * np.linspace(0, 3, 51))
    db = from_s_get_logabs_db(s)
    assert db.shape == freqs.shape
    assert np.isclose(extent([0, 1, 2], [0, 2, 4]), (-0.5, 2.5, -1.0, 5.0)).all()
    norm = get_norm(db)
    assert np.isclose(norm.min(), 0.05) and np.isclose(norm.max(), 0.95)
    print("\n[ok] utility functions (extent / get_norm / from_s_get_logabs_db)")

    # 2) circuit diagram
    fig, _ = draw_JPA_text_circuit()
    circuit_png = OUT / "jpa_test_circuit.png"
    fig.savefig(circuit_png, dpi=130, bbox_inches="tight")
    plt.close(fig)
    print(f"[ok] circuit diagram -> {circuit_png}")

    # 3) optimizer against synthetic JPA model
    xs, ys, opt = run_optimizer()
    best = opt.get_result().x
    print("[ok] NgOpt optimization (nevergrad TwoPointsDE)")
    print(f"       best working point: MW_freq={best[0]/1e9:.6f} GHz, "
          f"MW_power={best[1]:.3f} dBm, DC_bias={best[2]*1e3:.2f} mV")
    print(f"       best synthetic gain: {synthetic_snr(*best):.2f} dB "
          f"(peak achievable ~18 dB)")

    labels = [v["label"] for v in JPA_var_config["opt_params"].values()]
    fig, ax = plt.subplots(2, 2, figsize=[9, 5])
    ax = ax.flatten()
    for i in range(3):
        ax[i].plot(xs[:, i], ".-")
        ax[i].set_xlabel("Iteration")
        ax[i].set_ylabel(labels[i])
    ax[3].plot(ys, "o-", color="tab:green")
    ax[3].set_xlabel("Iteration")
    ax[3].set_ylabel("Best gain so far (dB)")
    fig.suptitle("JPA auto working-point optimization (synthetic model)")
    fig.tight_layout()
    conv_png = OUT / "jpa_optimization_convergence.png"
    fig.savefig(conv_png, dpi=130, bbox_inches="tight")
    plt.close(fig)
    print(f"[ok] convergence figure -> {conv_png}")

    print("\nAll environment checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

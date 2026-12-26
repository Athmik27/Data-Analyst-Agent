"""Chart rendering with matplotlib (headless)."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from ..errors import DabError  # noqa: E402

MAX_POINTS = 60
KINDS = ("bar", "line", "barh")


def make_chart(
    columns: list[str],
    rows: list[tuple],
    *,
    kind: str,
    x: str,
    y: list[str] | str,
    title: str,
    out_path: Path | str,
) -> Path:
    if kind not in KINDS:
        raise DabError(f"Chart kind must be one of {KINDS}, got {kind!r}")
    ys = [y] if isinstance(y, str) else list(y)
    df = pd.DataFrame(rows, columns=columns)
    missing = [c for c in [x, *ys] if c not in df.columns]
    if missing:
        raise DabError(f"Chart columns not in result: {missing}. Available: {list(df.columns)}")
    if df.empty:
        raise DabError("Cannot chart an empty result.")
    df = df.head(MAX_POINTS)
    for c in ys:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=130)
    labels = df[x].astype(str)
    if kind == "line":
        for c in ys:
            ax.plot(labels, df[c], marker="o", linewidth=2, label=c)
    elif kind == "bar":
        width = 0.8 / len(ys)
        for i, c in enumerate(ys):
            pos = [p + i * width for p in range(len(df))]
            ax.bar(pos, df[c], width=width, label=c)
        ax.set_xticks([p + 0.4 - width / 2 for p in range(len(df))])
        ax.set_xticklabels(labels)
    else:
        ax.barh(labels, df[ys[0]], label=ys[0])
        ax.invert_yaxis()
    ax.set_title(title, fontsize=12, fontweight="bold")
    if kind != "barh":
        ax.set_xlabel(x)
        ax.tick_params(axis="x", rotation=45 if len(df) > 6 else 0)
    if len(ys) > 1:
        ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y" if kind != "barh" else "x", alpha=0.25)
    fig.tight_layout()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out)
    plt.close(fig)
    return out

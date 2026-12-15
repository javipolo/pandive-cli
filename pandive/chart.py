"""Terminal charts (coloured, via ``plotext``).

``profile_chart`` draws a dive's depth profile (surface at the top, blue) with
temperature overlaid (red, right axis). ``series_chart`` plots a single numeric
series over time; ``bar_chart`` draws labelled horizontal bars.
All use ``plotext``, which is a hard dependency.
"""

from __future__ import annotations

import math
import re
import shutil

import plotext as plt


def term_width(default: int = 80) -> int:
    try:
        return shutil.get_terminal_size((default, 24)).columns
    except Exception:
        return default


def _int_ticks(lo: int, hi: int, n: int) -> list[int]:
    """Up to ``n`` evenly spaced whole-number ticks spanning [lo, hi]."""
    if hi <= lo:
        return [lo]
    step = max(1, round((hi - lo) / (n - 1)))
    ticks = list(range(lo, hi + 1, step))
    if ticks[-1] != hi:
        ticks.append(hi)
    return ticks


def series_chart(xs: list[float], ys: list[float | None], *,
                 title: str | None = None, ylabel: str = "",
                 xticks: list[tuple[float, str]] | None = None,
                 color: str = "cyan+", width: int | None = None,
                 height: int = 18, int_y: bool = False,
                 gaps: bool = False) -> list[str]:
    """Plot one numeric series as a coloured line with custom x tick labels.

    ``xticks`` is a list of (x position, label) for the x axis (e.g. dates).
    Missing values (None) are skipped and the line joins across them, unless
    ``gaps`` is set: then the line breaks there."""
    vals = [v for v in ys if v is not None]
    if not vals:
        return ["(no data to plot)"]
    if width is None:
        width = max(40, min(100, term_width() - 2))
    # plotext can't skip None; plot only the present points
    px = [x for x, v in zip(xs, ys, strict=True) if v is not None]
    py = [v for v in ys if v is not None]
    plt.clf()
    plt.theme("clear")
    if gaps:
        # one plot per run of consecutive present values; label only the first
        label = ylabel or None
        for seg in _segments(xs, ys):
            plt.plot([x for x, _ in seg], [v for _, v in seg], color=color, label=label)
            label = None
        plt.xlim(min(xs), max(xs))
    else:
        plt.plot(px, py, color=color, label=ylabel or None)
    if xticks:
        plt.xticks([p for p, _ in xticks], [lbl for _, lbl in xticks])
    if int_y:
        yt = _int_ticks(math.floor(min(py)), math.ceil(max(py)), 8)
        plt.yticks(yt, [str(t) for t in yt])
    if title:
        plt.title(title)
    plt.plotsize(width, height)
    return plt.build().split("\n")


def _segments(xs: list[float], ys: list[float | None]) -> list[list[tuple[float, float]]]:
    """Split a series into runs of consecutive non-None points."""
    out: list[list[tuple[float, float]]] = []
    run: list[tuple[float, float]] = []
    for x, v in zip(xs, ys, strict=True):
        if v is None:
            if run:
                out.append(run)
            run = []
        else:
            run.append((x, v))
    if run:
        out.append(run)
    return out


def bar_chart(labels: list[str], values: list[float | None], *,
              title: str | None = None, color: str = "cyan+",
              width: int | None = None) -> list[str]:
    """Horizontal bars, one per label, top to bottom in the given order.
    Labels with no value (None) are left out."""
    pairs = [(lbl, v) for lbl, v in zip(labels, values, strict=True) if v is not None]
    if not pairs:
        return ["(no data to plot)"]
    if width is None:
        width = max(40, min(100, term_width() - 2))
    plt.clf()
    plt.theme("clear")
    # plotext stacks horizontal bars bottom-up; reverse so the first is on top
    pairs.reverse()
    plt.bar([lbl for lbl, _ in pairs], [v for _, v in pairs],
            orientation="horizontal", color=color, width=0.6)
    if title:
        plt.title(title)
    plt.plotsize(width, min(60, 2 * len(pairs) + 5))
    return plt.build().split("\n")


def profile_chart(times: list[float], depths: list[float],
                  temps: list[float | None] | None = None, *,
                  width: int | None = None, height: int = 18,
                  title: str | None = None) -> list[str]:
    """Depth profile (surface at top, blue on the left axis), with temperature
    overlaid (red on the right axis) when the dive logged it. ``times`` in
    minutes, ``depths`` in metres, ``temps`` in °C (same length, None where
    missing)."""
    if not depths:
        return ["(no depth profile recorded)"]
    if width is None:
        width = max(40, min(90, term_width() - 2))
    plt.clf()
    plt.theme("clear")

    # draw temperature FIRST so depth is plotted on top of it (plotext lets the
    # last series win a shared cell) — depth must stay readable where they cross.
    # plotext ties legend order to draw order, so disable its legend (no labels)
    # and render our own below, in the natural depth-left / temp-right order.
    have_temp = bool(temps) and any(t is not None for t in temps)
    if have_temp:
        xt = [x for x, t in zip(times, temps, strict=True) if t is not None]  # type: ignore[arg-type]
        yt = [t for t in temps if t is not None]                 # type: ignore[union-attr]
        plt.plot(xt, yt, yside="right", color="red+", marker="braille")
        tticks = _int_ticks(math.floor(min(yt)), math.ceil(max(yt)), 7)
        plt.yticks(tticks, [str(t) for t in tticks], yside="right")

    # negate depth so the surface (0) sits at the top; relabel ticks positive
    plt.plot(times, [-d for d in depths], yside="left", color="blue+")
    dmax = int(max(depths)) or 1
    dticks = _int_ticks(0, dmax, 7)
    plt.yticks([-t for t in dticks], [str(t) for t in dticks], yside="left")

    # x axis ticked every 15 minutes
    tmax = round(times[-1]) or 1
    xticks = list(range(0, int(tmax) + 1, 15)) or [0]
    plt.xticks(xticks, [str(t) for t in xticks])

    # x-axis label is drawn by us in the footer (merged with the legend), so no
    # plt.xlabel() here
    if title:
        plt.title(title)
    plt.plotsize(width, height)
    lines = plt.build().split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    lines.extend(_profile_footer(lines, "depth (m)", "temp (°C)" if have_temp else None))
    return lines


def samples_chart(times: list[float],
                  series: list[tuple[str, list[float | None], bool, bool]], *,
                  width: int | None = None, height: int = 18,
                  title: str | None = None) -> list[str]:
    """One or two per-sample series of a dive over time, the first on the left axis
    (blue), the second on its own right axis (red). Each series is (label, values,
    downwards, from_zero): ``downwards`` puts 0 at the top, as for depths, and
    ``from_zero`` starts the axis at 0. Lines break where a value is missing."""
    if width is None:
        width = max(40, min(90, term_width() - 2))
    plt.clf()
    plt.theme("clear")
    sides = [("left", "blue+"), ("right", "red+")]
    # right axis first, so the left series wins the cells where they cross
    for (_, values, down, from_zero), (side, color) in reversed(
            list(zip(series, sides, strict=False))):
        sign = -1 if down else 1
        for seg in _segments(times, values):
            plt.plot([x for x, _ in seg], [sign * v for _, v in seg], yside=side,
                     color=color)
        present = [v for v in values if v is not None]
        lo = 0 if from_zero else math.floor(min(present))
        hi = max(math.ceil(max(present)), lo + 1)
        plt.ylim(*sorted((sign * lo, sign * hi)), yside=side)
        ticks = _int_ticks(lo, hi, 7)
        plt.yticks([sign * t for t in ticks], [str(t) for t in ticks], yside=side)
    plt.xlim(times[0], max(times[-1], times[0] + 1))
    xticks = list(range(0, int(times[-1]) + 1, 15))
    plt.xticks(xticks, [str(t) for t in xticks])
    if title:
        plt.title(title)
    plt.plotsize(width, height)
    lines = plt.build().split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    labels = [s[0] for s in series]
    lines.extend(_profile_footer(lines, labels[0], labels[1] if labels[1:] else None,
                                 right_mark="▬"))
    return lines


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _profile_footer(lines: list[str], left_label: str,
                    right_label: str | None, right_mark: str = "·") -> list[str]:
    """Footer combining the x-axis label with the legend: left-axis label at the far
    left (blue), `time (min)` centred, right-axis label at the far right (red).
    Falls back to two lines (centred label, then the labels) when it won't fit."""
    blue, red, reset = "\033[94m", "\033[91m", "\033[0m"
    width = max((len(_ANSI_RE.sub("", ln).rstrip()) for ln in lines), default=40)
    left, mid = f"▬ {left_label}", "time (min)"
    right = f"{right_mark} {right_label}" if right_label else ""
    lL, lC, lR = len(left), len(mid), len(right)

    def colour(plain: str) -> str:
        """Colour the first lL chars blue and the last lR chars red."""
        tail = red + plain[width - lR:] + reset if lR else plain[width - lR:]
        return blue + plain[:lL] + reset + plain[lL:width - lR] + tail

    cstart = (width - lC) // 2
    if cstart >= lL + 1 and cstart + lC <= width - lR - (1 if lR else 0):
        buf = list(" " * width)
        for i, ch in enumerate(mid):
            buf[cstart + i] = ch
        for i, ch in enumerate(left):
            buf[i] = ch
        for i, ch in enumerate(right):
            buf[width - lR + i] = ch
        return [colour("".join(buf))]
    # fallback: centred label on its own line, then the labels left/right
    buf = list(" " * width)
    for i, ch in enumerate(left):
        buf[i] = ch
    for i, ch in enumerate(right):
        buf[width - lR + i] = ch
    return [" " * max(0, (width - lC) // 2) + mid, colour("".join(buf))]

"""Small DSP helpers shared by indicators and plots."""
from __future__ import annotations

import numpy as np
from scipy import signal


def amplitude_spectrum(x: np.ndarray, fs: float, nfft: int | None = None, avg: int = 1):
    """Single-sided amplitude spectrum (peak units) with a Hann window, Welch-averaged
    over ``avg`` segments. Returns (freqs, amplitude)."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 16:
        return np.zeros(1), np.zeros(1)
    x = x - x.mean()
    seg = len(x) // max(avg, 1) if nfft is None else min(nfft, len(x))
    seg = max(seg, 16)
    win = np.hanning(seg)
    step = seg if avg <= 1 else max((len(x) - seg) // max(avg - 1, 1), 1)
    specs = []
    for i in range(0, len(x) - seg + 1, step):
        X = np.fft.rfft(x[i:i + seg] * win)
        specs.append(np.abs(X))
        if len(specs) >= max(avg, 1):
            break
    a = np.mean(specs, axis=0) * 2.0 / win.sum()
    f = np.fft.rfftfreq(seg, 1.0 / fs)
    return f, a


def band_rms(x, fs, lo, hi):
    """RMS within [lo, hi] Hz computed from the power spectrum (Parseval)."""
    x = np.asarray(x, float)
    x = x - np.mean(x)
    n = len(x)
    if n < 8:
        return float("nan")
    X = np.fft.rfft(x * np.hanning(n))
    p = np.abs(X) ** 2
    f = np.fft.rfftfreq(n, 1.0 / fs)
    hi = fs / 2 if hi <= 0 else hi
    m = (f >= lo) & (f <= hi)
    # Hann power correction: sum(w^2)
    return float(np.sqrt(2.0 * p[m].sum() / np.sum(np.hanning(n) ** 2) / n))


def bandpass(x, fs, lo, hi, order=4):
    nyq = fs / 2
    hi = min(hi if hi > 0 else nyq * 0.99, nyq * 0.99)
    lo = max(lo, 0.0)
    if lo <= 0:
        sos = signal.butter(order, hi / nyq, btype="low", output="sos")
    else:
        sos = signal.butter(order, [lo / nyq, hi / nyq], btype="band", output="sos")
    return signal.sosfiltfilt(sos, x)


def peak_near(f, a, f0, tol_hz):
    """Largest amplitude within f0 ± tol."""
    if f0 is None or f0 <= 0:
        return float("nan")
    m = (f >= f0 - tol_hz) & (f <= f0 + tol_hz)
    return float(a[m].max()) if m.any() else float("nan")

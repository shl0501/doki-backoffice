"""문미 억양(F0 컨투어) 분석 CLI.

각 wav의 마지막 유성 구간에서 피치가 오르는지/내리는지 측정한다.
한국어 종결 억양 위반(의문문인데 하강, 평서문인데 상승) 검출용.

사용: python prosody_check.py --in wavs.jsonl --out contours.jsonl
입력: {id, wav} JSONL (16kHz mono wav 권장 — 다른 포맷도 Praat이 처리)
출력: {id, ok, ...} JSONL. 측정 실패 행은 {id, ok: false, reason}.

문미 억양 필드 (이름·의미 고정 — 억양 게이트가 이 값에 묶여 있다):
  f0_median_hz         유성 구간 F0 중앙값 (Hz)
  final_delta_st       문미 최후 0.18s 중앙값 − 직전 0.30s 중앙값 (세미톤)
  final_slope_st_s     최후 0.4s 유성 구간의 선형 기울기 (세미톤/초)
  voiced_ratio         전체 프레임 중 유성 비율
  contour              rise (≥ +1.0st) / fall (≤ -1.0st) / flat

감정 판정용 보조 필드 (측정 실패 시 None):
  f0_std_st, f0_range_st               억양 기복 (표준편차, p5~p95 폭)
  intensity_mean_db/_std_db/_range_db  최댓값 −30dB 위 구간의 에너지
  hnr_mean_db                          harmonics-to-noise (dB)
  voiced_rate_hz                       유성 구간 전환 수 / 길이 — 발화 속도 근사
  jitter_local_pct                     주기 간 F0 흔들림 (%)
  shimmer_local_pct                    주기 간 진폭 흔들림 (%)
  alpha_ratio_db                       10·log10(E(1k~5k)/E(50~1k)) — 음(−)일수록 어둡다
  hammarberg_db                        Ltas 최대준위 (0~2k)−(2k~5k) dB — 양(+)일수록 어둡다

지표별 근사의 범위: voice-lab/docs/emotion/audio-probe.md
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
import parselmouth


def log(msg):
    print(f"[prosody_check] {msg}", flush=True)


def analyze(path):
    snd = parselmouth.Sound(str(path))
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=75, pitch_ceiling=500)
    f0 = pitch.selected_array["frequency"]
    times = pitch.xs()
    voiced = f0 > 0
    if voiced.sum() < 10:
        return {"ok": False, "reason": "voiced frames < 10"}

    v_times = times[voiced]
    v_f0 = f0[voiced]
    st = 12 * np.log2(v_f0 / 100.0)  # 100Hz 기준 세미톤

    # 문미: 마지막 유성 프레임 기준 뒤쪽 0.18s vs 그 직전 0.30s
    t_end = v_times[-1]
    tail_mask = v_times >= t_end - 0.18
    prev_mask = (v_times >= t_end - 0.48) & (v_times < t_end - 0.18)
    if tail_mask.sum() < 3 or prev_mask.sum() < 3:
        return {"ok": False, "reason": "final region too short"}

    final_delta = float(np.median(st[tail_mask]) - np.median(st[prev_mask]))

    # 최후 0.4s 유성 구간 선형 기울기 (세미톤/초)
    reg_mask = v_times >= t_end - 0.4
    slope = 0.0
    if reg_mask.sum() >= 4:
        coeffs = np.polyfit(v_times[reg_mask], st[reg_mask], 1)
        slope = float(coeffs[0])

    contour = "rise" if final_delta >= 1.0 else "fall" if final_delta <= -1.0 else "flat"
    result = {
        "ok": True,
        "f0_median_hz": float(np.median(v_f0)),
        "final_delta_st": round(final_delta, 3),
        "final_slope_st_s": round(slope, 3),
        "voiced_ratio": round(float(voiced.mean()), 3),
        "contour": contour,
    }
    result.update(extra_features(snd, st, voiced, times))
    return result


def extra_features(snd, st, voiced, times):
    """감정 판정용 보조 측정. 계산에 실패한 항목은 None으로 남기고 예외를 던지지 않는다."""
    out = {
        "f0_std_st": None, "f0_range_st": None,
        "intensity_mean_db": None, "intensity_std_db": None, "intensity_range_db": None,
        "hnr_mean_db": None, "voiced_rate_hz": None,
        "jitter_local_pct": None, "shimmer_local_pct": None,
        "alpha_ratio_db": None, "hammarberg_db": None,
    }

    # 억양 기복. range는 전 구간 min~max가 아니라 p5~p95 폭이다.
    if st.size >= 10:
        out["f0_std_st"] = round(float(np.std(st)), 3)
        lo, hi = np.percentile(st, [5, 95])
        out["f0_range_st"] = round(float(hi - lo), 3)

    # 에너지. 최댓값 −30dB 위 구간만 골라 평균·표준편차·p5~p95 폭을 낸다.
    try:
        intensity = snd.to_intensity(minimum_pitch=75.0, time_step=0.01)
        values = np.asarray(intensity.values).ravel()
        values = values[np.isfinite(values)]
        loud = values[values > (values.max() - 30.0)] if values.size else values
        if loud.size >= 5:
            out["intensity_mean_db"] = round(float(np.mean(loud)), 2)
            out["intensity_std_db"] = round(float(np.std(loud)), 2)
            lo, hi = np.percentile(loud, [5, 95])
            out["intensity_range_db"] = round(float(hi - lo), 2)
    except Exception:  # noqa: BLE001 — 보조 측정은 조용히 비운다
        pass

    # harmonics-to-noise 평균.
    try:
        harmonicity = snd.to_harmonicity_cc(time_step=0.01, minimum_pitch=75.0)
        hnr = np.asarray(harmonicity.values).ravel()
        hnr = hnr[np.isfinite(hnr) & (hnr > -100.0)]  # 무음 프레임은 -200으로 채워진다
        if hnr.size >= 5:
            out["hnr_mean_db"] = round(float(np.mean(hnr)), 2)
    except Exception:  # noqa: BLE001
        pass

    # jitter는 성대 주기 길이의, shimmer는 진폭의 주기 간 흔들림(%).
    # 파라미터는 Praat 기본값(0.0001/0.02/1.3/1.6).
    try:
        point_process = parselmouth.praat.call(snd, "To PointProcess (periodic, cc)", 75, 500)
        jitter = parselmouth.praat.call(point_process, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3)
        shimmer = parselmouth.praat.call([snd, point_process], "Get shimmer (local)", 0, 0, 0.0001, 0.02, 1.3, 1.6)
        if math.isfinite(jitter):
            out["jitter_local_pct"] = round(float(jitter) * 100.0, 3)
        if math.isfinite(shimmer):
            out["shimmer_local_pct"] = round(float(shimmer) * 100.0, 3)
    except Exception:  # noqa: BLE001
        pass

    # 음색 지표 둘. 유성 구간만 자르지 않고 발화 전체 스펙트럼에서 계산한다.
    try:
        spectrum = snd.to_spectrum()
        low_energy = spectrum.get_band_energy(50, 1000)
        high_energy = spectrum.get_band_energy(1000, 5000)
        if low_energy > 0 and high_energy > 0:
            out["alpha_ratio_db"] = round(10.0 * math.log10(high_energy / low_energy), 2)
        ltas = parselmouth.praat.call(snd, "To Ltas", 100)
        low_peak = parselmouth.praat.call(ltas, "Get maximum", 0, 2000, "None")
        high_peak = parselmouth.praat.call(ltas, "Get maximum", 2000, 5000, "None")
        if math.isfinite(low_peak) and math.isfinite(high_peak):
            out["hammarberg_db"] = round(float(low_peak - high_peak), 2)
    except Exception:  # noqa: BLE001
        pass

    # 발화 속도 근사 — 음절이 아니라 무성→유성 전환 횟수를 전체 길이로 나눈다.
    span = float(times[-1] - times[0]) if times.size >= 2 else 0.0
    if span > 0.2:
        onsets = int(np.count_nonzero(voiced[1:] & ~voiced[:-1]))
        out["voiced_rate_hz"] = round(onsets / span, 3)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="infile", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    rows = [json.loads(line) for line in Path(args.infile).read_text(encoding="utf-8").splitlines() if line.strip()]
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out:
        for i, row in enumerate(rows, 1):
            try:
                result = analyze(row["wav"])
            except Exception as error:  # noqa: BLE001
                result = {"ok": False, "reason": f"{type(error).__name__}: {error}"}
            result["id"] = row["id"]
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            if i % 50 == 0:
                log(f"{i}/{len(rows)}")
    log(f"완료 {len(rows)}개 → {out_path}")


if __name__ == "__main__":
    main()

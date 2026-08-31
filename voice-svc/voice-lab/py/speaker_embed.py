"""화자 임베딩 CLI (ECAPA-TDNN, speechbrain/spkrec-ecapa-voxceleb).

Node 오케스트레이터가 execFile로 호출한다. 결과는 --out 파일로만 쓰고
stdout에는 진행 로그만 남긴다 (exit 0 = 성공, 1 = 실패).

입력 오디오는 Node 쪽에서 이미 16kHz mono wav로 변환되어 있다고 가정하되,
방어적으로 리샘플/모노 다운믹스를 수행한다.

모드:
  embed     --in wavs.jsonl({id,wav}) --out emb.jsonl({id,emb[192],duration_s})
  centroid  --in emb.jsonl --out centroid.json (정규화 centroid + within 쌍 유사도 분포)
  score     --in emb.jsonl --profile centroid.json --out scores.json (id별 cosine + 요약)
  calibrate --in emb.jsonl --pairs pairs.json({pairs:[{a,b,label:'same'|'diff'}]})
            --out calibration.json (EER threshold, AUC, same/diff 분포)
  selftest  --out selftest.json (합성 신호로 임베딩 경로/결정성 검증)
"""

import argparse
import json
import math
import sys
from pathlib import Path


def log(msg):
    print(f"[speaker_embed] {msg}", flush=True)


def load_model():
    import torch  # noqa: F401
    try:
        from speechbrain.inference.speaker import EncoderClassifier
    except ImportError:  # speechbrain < 1.0
        from speechbrain.pretrained import EncoderClassifier
    cache = Path(__file__).parent / ".cache" / "spkrec-ecapa-voxceleb"
    kwargs = dict(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=str(cache),
        run_opts={"device": "cpu"},
    )
    try:
        # 체크포인트는 심볼릭 링크가 아니라 복사로 가져온다.
        from speechbrain.utils.fetching import LocalStrategy
        model = EncoderClassifier.from_hparams(**kwargs, local_strategy=LocalStrategy.COPY)
    except (ImportError, TypeError):
        # local_strategy 인자가 없는 speechbrain에서는 기본 전략으로 떨어진다.
        model = EncoderClassifier.from_hparams(**kwargs)
    model.eval()
    return model


def load_wav_16k_mono(path):
    # wav 읽기는 soundfile, 채널이 여럿이면 평균으로 모노화, 16kHz가 아닐 때만 리샘플한다.
    # 반환: (tensor(1, samples), 초 단위 길이)
    import soundfile
    import torch
    data, sr = soundfile.read(path, dtype="float32", always_2d=True)
    wav = torch.from_numpy(data.T)  # (channels, samples)
    if wav.size(0) > 1:
        wav = wav.mean(dim=0, keepdim=True)
    if sr != 16000:
        import torchaudio
        wav = torchaudio.functional.resample(wav, sr, 16000)
    return wav.to(torch.float32), wav.size(-1) / 16000.0


def embed_tensor(model, wav):
    import torch
    with torch.no_grad():
        emb = model.encode_batch(wav)
    vec = emb.squeeze().to(torch.float32)
    norm = vec.norm().item()
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("임베딩 norm이 0 또는 비유한값")
    return (vec / norm).tolist()


def cosine(a, b):
    return float(sum(x * y for x, y in zip(a, b)))  # 입력이 이미 단위 벡터


def read_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def dist_summary(values):
    if not values:
        return {"count": 0}
    vals = sorted(values)
    n = len(vals)
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n if n > 1 else 0.0
    def pct(p):
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return vals[idx]
    return {
        "count": n,
        "mean": mean,
        "std": math.sqrt(var),
        "min": vals[0],
        "p10": pct(0.10),
        "p50": pct(0.50),
        "p90": pct(0.90),
        "max": vals[-1],
    }


def mode_embed(args):
    rows = read_jsonl(args.infile)
    if not rows:
        raise SystemExit("입력 jsonl이 비어 있습니다")
    model = load_model()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out:
        for i, row in enumerate(rows, 1):
            wav, duration = load_wav_16k_mono(row["wav"])
            vec = embed_tensor(model, wav)
            out.write(json.dumps({
                "id": row["id"],
                "emb": vec,
                "duration_s": round(duration, 3),
            }, ensure_ascii=False) + "\n")
            log(f"embed {i}/{len(rows)}: {row['id']} ({duration:.1f}s)")
    log(f"완료 → {out_path}")


def load_embeddings(path):
    rows = read_jsonl(path)
    return {row["id"]: row["emb"] for row in rows}


def mode_centroid(args):
    embs = load_embeddings(args.infile)
    if len(embs) < 2:
        raise SystemExit("centroid에는 임베딩 2개 이상이 필요합니다")
    dim = len(next(iter(embs.values())))
    centroid = [0.0] * dim
    for vec in embs.values():
        for i, v in enumerate(vec):
            centroid[i] += v
    norm = math.sqrt(sum(v * v for v in centroid))
    centroid = [v / norm for v in centroid]
    ids = list(embs)
    within = [
        cosine(embs[ids[i]], embs[ids[j]])
        for i in range(len(ids))
        for j in range(i + 1, len(ids))
    ]
    to_centroid = {i: cosine(v, centroid) for i, v in embs.items()}
    write_json(args.out, {
        "model": "speechbrain/spkrec-ecapa-voxceleb",
        "dim": dim,
        "member_count": len(ids),
        "member_ids": ids,
        "centroid": centroid,
        "within_pairs": dist_summary(within),
        "to_centroid": dist_summary(list(to_centroid.values())),
        "to_centroid_by_id": to_centroid,
    })
    log(f"centroid 완료 ({len(ids)}개) → {args.out}")


def mode_score(args):
    embs = load_embeddings(args.infile)
    profile = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    centroid = profile["centroid"]
    scores = {i: cosine(v, centroid) for i, v in embs.items()}
    write_json(args.out, {
        "profile_members": profile.get("member_count"),
        "scores": scores,
        "summary": dist_summary(list(scores.values())),
    })
    log(f"score 완료 ({len(scores)}개) → {args.out}")


def mode_calibrate(args):
    embs = load_embeddings(args.infile)
    spec = json.loads(Path(args.pairs).read_text(encoding="utf-8"))
    same, diff = [], []
    skipped = 0
    for pair in spec["pairs"]:
        a, b = embs.get(pair["a"]), embs.get(pair["b"])
        if a is None or b is None:
            skipped += 1
            continue
        (same if pair["label"] == "same" else diff).append(cosine(a, b))
    if len(same) < 10 or len(diff) < 10:
        raise SystemExit(f"쌍이 부족합니다 (same={len(same)}, diff={len(diff)}, skipped={skipped})")

    import numpy as np
    from sklearn.metrics import roc_curve, roc_auc_score
    labels = np.concatenate([np.ones(len(same)), np.zeros(len(diff))])
    scores = np.array(same + diff)
    auc = float(roc_auc_score(labels, scores))
    fpr, tpr, thresholds = roc_curve(labels, scores)
    fnr = 1 - tpr
    idx = int(np.nanargmin(np.abs(fnr - fpr)))
    eer = float((fpr[idx] + fnr[idx]) / 2)
    threshold_eer = float(thresholds[idx])

    write_json(args.out, {
        "model": "speechbrain/spkrec-ecapa-voxceleb",
        "pair_counts": {"same": len(same), "diff": len(diff), "skipped": skipped},
        "auc": auc,
        "eer": eer,
        "threshold_eer": threshold_eer,
        "same": dist_summary(same),
        "diff": dist_summary(diff),
    })
    log(f"calibrate 완료 EER={eer:.4f} threshold={threshold_eer:.4f} AUC={auc:.4f} → {args.out}")


def mode_selftest(args):
    import torch
    model = load_model()
    torch.manual_seed(7)
    sr = 16000

    def synth(f0, seed):
        g = torch.Generator().manual_seed(seed)
        t = torch.arange(sr * 3, dtype=torch.float32) / sr
        sig = torch.zeros_like(t)
        for k, gain in ((1, 1.0), (2, 0.5), (3, 0.25), (5, 0.15)):
            sig += gain * torch.sin(2 * math.pi * f0 * k * t)
        sig += 0.05 * torch.randn(t.shape, generator=g)
        return (sig / sig.abs().max()).unsqueeze(0)

    low = synth(120, 1)
    high = synth(310, 2)
    emb_low_1 = embed_tensor(model, low)
    emb_low_2 = embed_tensor(model, low)
    emb_high = embed_tensor(model, high)

    checks = {
        "dim_192": len(emb_low_1) == 192,
        "deterministic": cosine(emb_low_1, emb_low_2) > 0.999,
        "distinct_signals_not_identical": cosine(emb_low_1, emb_high) < 0.999,
    }
    result = {
        "ok": all(checks.values()),
        "checks": checks,
        "self_cosine": cosine(emb_low_1, emb_low_2),
        "cross_cosine": cosine(emb_low_1, emb_high),
    }
    if args.out:
        write_json(args.out, result)
    log(f"selftest: {json.dumps(result['checks'])}")
    if not result["ok"]:
        raise SystemExit("selftest 실패")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["embed", "centroid", "score", "calibrate", "selftest"])
    parser.add_argument("--in", dest="infile")
    parser.add_argument("--out")
    parser.add_argument("--profile")
    parser.add_argument("--pairs")
    args = parser.parse_args()

    required = {
        "embed": ("infile", "out"),
        "centroid": ("infile", "out"),
        "score": ("infile", "out", "profile"),
        "calibrate": ("infile", "out", "pairs"),
        "selftest": (),
    }[args.mode]
    for name in required:
        if not getattr(args, name):
            parser.error(f"{args.mode} 모드에는 --{'in' if name == 'infile' else name} 이 필요합니다")

    {
        "embed": mode_embed,
        "centroid": mode_centroid,
        "score": mode_score,
        "calibrate": mode_calibrate,
        "selftest": mode_selftest,
    }[args.mode](args)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:  # noqa: BLE001 — CLI 경계에서 메시지만 남기고 실패 코드 반환
        log(f"오류: {type(error).__name__}: {error}")
        sys.exit(1)

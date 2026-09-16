"""감정 표현 임베딩 CLI.

wav2vec2 백본의 시간 평균 표현(1024차)을 단위 벡터로 꺼내고, 축별 centroid와
코사인으로 비교한다. 화자 임베딩은 speaker_embed.py가 따로 낸다.

사용: python emotion_embed.py embed --in wavs.jsonl --out emb.jsonl

모드 (speaker_embed.py와 같은 계약):
  embed     --in wavs.jsonl({id,wav}) --out emb.jsonl({id,emb[dim],duration_s})
  centroid  --in emb.jsonl --out centroid.json (정규화 centroid + within 쌍 분포)
  score     --in emb.jsonl --profile centroid.json --out scores.json
  selftest  --out selftest.json (합성 신호로 임베딩 경로/결정성 검증)

결과는 파일로만 주고받는다. stdout은 로그 전용이다.
모델·표현 선택: voice-lab/docs/emotion/audio-probe.md 부록 B
"""

import argparse
import json
import math
import sys
from pathlib import Path

# 감정 차원(각성·지배·정서가)으로 미세조정된 wav2vec2. MSP-Podcast 학습.
# transformers로 직접 불러온다.
MODEL_SOURCE = "audeering/wav2vec2-large-robust-12-ft-emotion-msp-dim"


def log(msg):
    print(f"[emotion_embed] {msg}", flush=True)


_MODEL_CACHE = {}


def load_model():
    """특징 추출기와 Wav2Vec2Model 백본을 불러 캐시한다. 분류 헤드는 싣지 않는다."""
    if "model" in _MODEL_CACHE:
        return _MODEL_CACHE["model"]
    import torch
    from transformers import AutoFeatureExtractor, Wav2Vec2Model

    extractor = AutoFeatureExtractor.from_pretrained(MODEL_SOURCE)
    model = Wav2Vec2Model.from_pretrained(MODEL_SOURCE)
    model.eval()
    torch.set_num_threads(max(1, (torch.get_num_threads() or 4)))
    _MODEL_CACHE["model"] = (extractor, model)
    return _MODEL_CACHE["model"]


def load_wav_16k_mono(path):
    """wav을 soundfile로 읽어 모노로 합치고, 16kHz가 아니면 torchaudio로 리샘플한다.

    반환: (tensor(1, samples), 초 단위 길이)
    """
    import torch
    import torchaudio
    import soundfile

    data, sr = soundfile.read(path, dtype="float32", always_2d=True)
    wav = torch.from_numpy(data.T)
    if wav.size(0) > 1:
        wav = wav.mean(dim=0, keepdim=True)
    if sr != 16000:
        wav = torchaudio.functional.resample(wav, sr, 16000)
    return wav.to(torch.float32), wav.size(-1) / 16000.0


def embed_tensor(bundle, wav):
    """백본 마지막 은닉 상태를 시간 축으로 평균해 L2 정규화한 벡터를 돌려준다."""
    import torch

    extractor, model = bundle
    samples = wav.squeeze(0).numpy()
    inputs = extractor(samples, sampling_rate=16000, return_tensors="pt")
    with torch.no_grad():
        hidden = model(**inputs).last_hidden_state  # (1, T, 1024)
        vec = hidden.mean(dim=1).squeeze().to(torch.float32)
    norm = vec.norm().item()
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("임베딩 norm이 0 또는 비유한값")
    return (vec / norm).tolist()


def cosine(a, b):
    return float(sum(x * y for x, y in zip(a, b)))  # 입력이 이미 단위 벡터


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def dist_summary(values):
    """count·mean·std·min·p10·p50·p90·max. speaker_embed.py의 같은 이름 함수와 같은 형태다."""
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
        "count": n, "mean": mean, "std": math.sqrt(var), "min": vals[0],
        "p10": pct(0.10), "p50": pct(0.50), "p90": pct(0.90), "max": vals[-1],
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
                "id": row["id"], "emb": vec, "duration_s": round(duration, 3),
            }, ensure_ascii=False) + "\n")
            if i % 25 == 0 or i == len(rows):
                log(f"embed {i}/{len(rows)}")
    log(f"완료 → {out_path}")


def load_embeddings(path):
    return {row["id"]: row["emb"] for row in read_jsonl(path)}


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
        for i in range(len(ids)) for j in range(i + 1, len(ids))
    ]
    to_centroid = {i: cosine(v, centroid) for i, v in embs.items()}
    write_json(args.out, {
        "model": MODEL_SOURCE,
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


def mode_selftest(args):
    """합성 신호로 세 가지를 확인한다.

    차원이 양수인가, 같은 입력이 같은 벡터를 내는가(self cosine > 0.999),
    다른 신호가 같은 벡터가 되지 않는가(cross cosine < 0.999).
    """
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
        "dim_positive": len(emb_low_1) > 0,
        "deterministic": cosine(emb_low_1, emb_low_2) > 0.999,
        "distinct_signals_not_identical": cosine(emb_low_1, emb_high) < 0.999,
    }
    result = {
        "ok": all(checks.values()),
        "model": MODEL_SOURCE,
        "dim": len(emb_low_1),
        "checks": checks,
        "self_cosine": cosine(emb_low_1, emb_low_2),
        "cross_cosine": cosine(emb_low_1, emb_high),
    }
    if args.out:
        write_json(args.out, result)
    log(f"selftest: dim={result['dim']} {json.dumps(result['checks'])}")
    if not result["ok"]:
        raise SystemExit("selftest 실패")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["embed", "centroid", "score", "selftest"])
    parser.add_argument("--in", dest="infile")
    parser.add_argument("--out")
    parser.add_argument("--profile")
    args = parser.parse_args()

    required = {
        "embed": ("infile", "out"),
        "centroid": ("infile", "out"),
        "score": ("infile", "out", "profile"),
        "selftest": (),
    }[args.mode]
    for name in required:
        if not getattr(args, name):
            parser.error(f"{args.mode} 모드에는 --{'in' if name == 'infile' else name} 이 필요합니다")

    {
        "embed": mode_embed,
        "centroid": mode_centroid,
        "score": mode_score,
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

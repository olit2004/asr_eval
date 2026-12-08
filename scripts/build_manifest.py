"""Download and freeze Sagalee and WAXAL Afaan Oromo test manifests."""

import argparse
import io
import json
import os
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from datasets import Audio, load_dataset
from huggingface_hub import hf_hub_download
import librosa
import numpy as np
import soundfile as sf
from tqdm import tqdm

from data.manifest import build_and_validate, validate_manifest, write_checksums

REPO_ROOT = Path(".")
DEFAULT_AUDIO_DIR = REPO_ROOT / "data" / "audio"
DEFAULT_MANIFEST_DIR = REPO_ROOT / "data" / "manifests"
DEFAULT_SHA_PATH = REPO_ROOT / "results" / "phase_a" / "MANIFESTS.sha256"

DATASET_CONFIGS = {
    "sagalee": {
        "hf_id": "turiabu/Sagalee",
        "test_files": ["data/test-00000-of-00001.parquet"],
        "split": "test",
        "id_field": "utterance_id",
        "text_field": "transcription",
        "dialect_field": "dialect",
        "condition_default": "read_speech",
        "manifest_name": "sagalee_test_manifest.jsonl",
    },
    "waxal": {
        "hf_id": "google/WaxalNLP",
        "test_files": [
            "data/ASR/orm/orm-test-00000.parquet",
            "data/ASR/orm/orm-test-00001.parquet",
        ],
        "split": "test",
        "id_field": "id",
        "text_field": "transcription",
        "dialect_field": None,
        "condition_default": "unknown",
        "manifest_name": "waxal_test_manifest.jsonl",
    },
}


def _export_audio_wav(audio_dict: dict, out_wav: Path, target_sr: int = 16000) -> float:
    """Decode audio bytes/path and write a 16 kHz mono PCM WAV; return duration in seconds."""
    if out_wav.exists() and out_wav.stat().st_size > 44:
        return float(sf.info(str(out_wav)).duration)

    raw_bytes = audio_dict.get("bytes")
    src = io.BytesIO(raw_bytes) if raw_bytes is not None else str(audio_dict["path"])
    data, sr = sf.read(src, dtype="float32", always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    if sr != target_sr:
        mono = librosa.resample(mono, orig_sr=sr, target_sr=target_sr)
    mono = np.ascontiguousarray(mono, dtype=np.float32)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), mono, target_sr, subtype="PCM_16")
    return float(len(mono) / target_sr)


def build_dataset_manifest(name: str, limit: int | None = None) -> Path:
    """Download only the test parquet shards, export WAVs, build, validate, and audit."""
    cfg = DATASET_CONFIGS[name]
    print(f"Downloading {cfg['hf_id']} test parquet files: {cfg['test_files']}...")
    local_parquets = [
        hf_hub_download(repo_id=cfg["hf_id"], filename=rel_path, repo_type="dataset")
        for rel_path in cfg["test_files"]
    ]
    ds = load_dataset("parquet", data_files={"test": local_parquets}, split="test")
    ds = ds.cast_column("audio", Audio(decode=False))

    if limit is not None:
        ds = ds.select(range(min(limit, len(ds))))

    raw_items: list[dict] = []
    audio_subdir = DEFAULT_AUDIO_DIR / name

    for idx, row in enumerate(tqdm(ds, desc=f"Exporting {name}")):
        utt_id = str(row.get(cfg["id_field"]) or f"{name}_{idx:05d}").strip()
        safe_id = utt_id.replace("/", "_")
        out_wav = audio_subdir / f"{safe_id}.wav"

        duration = _export_audio_wav(row["audio"], out_wav)
        dialect_val = row.get(cfg["dialect_field"]) if cfg["dialect_field"] else None

        raw_items.append(
            {
                "id": utt_id,
                "audio_path": out_wav.as_posix(),
                "reference": str(row.get(cfg["text_field"]) or ""),
                "duration_sec": duration,
                "source": name,
                "dialect": dialect_val or "unknown",
                "condition": cfg["condition_default"],
                "speaker_id": str(row.get("speaker_id") or "unknown"),
            }
        )

    out_manifest = DEFAULT_MANIFEST_DIR / cfg["manifest_name"]
    build_and_validate(raw_items, out_manifest, repo_root=REPO_ROOT)
    audit = validate_manifest(out_manifest, repo_root=REPO_ROOT)
    print(f"\n=== Audit Summary ({name}) ===")
    print(json.dumps(audit, indent=2, ensure_ascii=False))
    return out_manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build and validate frozen Phase A test manifests."
    )
    parser.add_argument(
        "--dataset",
        choices=["sagalee", "waxal", "all"],
        default="all",
        help="Which test set to download and freeze.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional utterance limit for testing.",
    )
    args = parser.parse_args()

    targets = ["sagalee", "waxal"] if args.dataset == "all" else [args.dataset]
    manifests = [build_dataset_manifest(name, limit=args.limit) for name in targets]
    write_checksums(manifests, DEFAULT_SHA_PATH)
    print(f"\nSaved manifest checksums to {DEFAULT_SHA_PATH}")


if __name__ == "__main__":
    main()

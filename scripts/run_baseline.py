"""Unified zero-shot ASR baseline runner for Phase A."""

from abc import ABC, abstractmethod
import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import torch
from tqdm import tqdm
from transformers import (
    AutoModelForCTC,
    AutoModelForSpeechSeq2Seq,
    AutoProcessor,
    Wav2Vec2ForCTC,
)

from data.audio import load_audio

MODEL_ALIASES: dict[str, str] = {
    "whisper": "openai/whisper-large-v3",
    "openai/whisper-large-v3": "openai/whisper-large-v3",
    "ethio-asr": "badrex/Ethio-ASR-oromo",
    "badrex/Ethio-ASR-oromo": "badrex/Ethio-ASR-oromo",
    "mms": "facebook/mms-1b-all",
    "facebook/mms-1b-all": "facebook/mms-1b-all",
}


class BaseASRAdapter(ABC):
    """Shared interface for Phase A zero-shot ASR baseline models."""

    @abstractmethod
    def transcribe(self, batch_audio: list[np.ndarray]) -> list[str]:
        """Transcribe a batch of 16 kHz mono float32 audio arrays."""

    def transcribe_with_metadata(
        self, batch_audio: list[np.ndarray]
    ) -> list[dict[str, Any]]:
        """Return hypothesis strings plus optional per-utterance metadata."""
        return [{"hypothesis": hyp} for hyp in self.transcribe(batch_audio)]


class WhisperAdapter(BaseASRAdapter):
    """Zero-shot Whisper adapter (auto-detects language and logs guessed code)."""

    def __init__(self, model_id: str, device: str) -> None:
        self.device = device
        self.dtype = torch.float16 if device.startswith("cuda") else torch.float32
        self.processor = AutoProcessor.from_pretrained(model_id)
        self.model = AutoModelForSpeechSeq2Seq.from_pretrained(
            model_id, torch_dtype=self.dtype
        ).to(device)
        self.model.eval()
        self.last_detected_languages: list[str] = []

    def transcribe(self, batch_audio: list[np.ndarray]) -> list[str]:
        inputs = self.processor(
            batch_audio,
            sampling_rate=16000,
            return_tensors="pt",
        )
        input_features = inputs.input_features.to(self.device, dtype=self.dtype)

        with torch.inference_mode():
            generated_ids = self.model.generate(
                input_features,
                task="transcribe",
                language=None,
            )

        texts = self.processor.batch_decode(generated_ids, skip_special_tokens=True)

        detected: list[str] = []
        for seq in generated_ids:
            lang = "unknown"
            if len(seq) > 1:
                tok = self.processor.tokenizer.decode([int(seq[1])])
                if tok.startswith("<|") and tok.endswith("|>"):
                    lang = tok[2:-2]
            detected.append(lang)
        self.last_detected_languages = detected

        return [t.strip() for t in texts]

    def transcribe_with_metadata(
        self, batch_audio: list[np.ndarray]
    ) -> list[dict[str, Any]]:
        hyps = self.transcribe(batch_audio)
        return [
            {"hypothesis": hyp, "detected_language": lang}
            for hyp, lang in zip(hyps, self.last_detected_languages)
        ]


class EthioASRAdapter(BaseASRAdapter):
    """Wav2Vec2-BERT CTC adapter for badrex/Ethio-ASR-oromo."""

    def __init__(self, model_id: str, device: str) -> None:
        self.device = device
        self.processor = AutoProcessor.from_pretrained(model_id)
        self.model = AutoModelForCTC.from_pretrained(model_id).to(device)
        self.model.eval()

    def transcribe(self, batch_audio: list[np.ndarray]) -> list[str]:
        inputs = self.processor(
            batch_audio,
            sampling_rate=16000,
            return_tensors="pt",
            padding=True,
        )
        inputs = {k: v.to(self.device) for k, v in inputs.items()}

        with torch.inference_mode():
            logits = self.model(**inputs).logits

        pred_ids = torch.argmax(logits, dim=-1)
        texts = self.processor.batch_decode(pred_ids)
        return [t.strip() for t in texts]


class MMSAdapter(BaseASRAdapter):
    """Meta MMS-1B CTC adapter with explicit Oromo (orm) language adapter."""

    def __init__(self, model_id: str, device: str, target_lang: str = "orm") -> None:
        self.device = device
        self.processor = AutoProcessor.from_pretrained(model_id)
        self.processor.tokenizer.set_target_lang(target_lang)
        self.model = Wav2Vec2ForCTC.from_pretrained(model_id)
        self.model.load_adapter(target_lang)
        self.model.to(device)
        self.model.eval()

    def transcribe(self, batch_audio: list[np.ndarray]) -> list[str]:
        inputs = self.processor(
            batch_audio,
            sampling_rate=16000,
            return_tensors="pt",
            padding=True,
        )
        inputs = {k: v.to(self.device) for k, v in inputs.items()}

        with torch.inference_mode():
            logits = self.model(**inputs).logits

        pred_ids = torch.argmax(logits, dim=-1)
        texts = self.processor.batch_decode(pred_ids)
        return [t.strip() for t in texts]


def resolve_device(device_arg: str) -> str:
    if device_arg == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return device_arg


def build_adapter(model_name: str, device: str) -> BaseASRAdapter:
    canonical = MODEL_ALIASES.get(model_name)
    if canonical is None:
        raise ValueError(
            f"Unknown model {model_name!r}. Choose from: {sorted(MODEL_ALIASES)}"
        )
    if canonical == "openai/whisper-large-v3":
        return WhisperAdapter(canonical, device=device)
    if canonical == "badrex/Ethio-ASR-oromo":
        return EthioASRAdapter(canonical, device=device)
    return MMSAdapter(canonical, device=device, target_lang="orm")


def load_completed_ids(out_path: Path) -> set[str]:
    if not out_path.exists():
        return set()
    completed: set[str] = set()
    with out_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            rec = json.loads(stripped)
            if "id" in rec:
                completed.add(str(rec["id"]))
    return completed


def run_inference(
    adapter: BaseASRAdapter,
    manifest_path: Path,
    out_path: Path,
    batch_size: int = 8,
    limit: int | None = None,
) -> int:
    """Run batched inference over manifest records with append-only resume support."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    records = [
        json.loads(line)
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if limit is not None:
        records = records[:limit]

    completed_ids = load_completed_ids(out_path)
    pending = [r for r in records if str(r["id"]) not in completed_ids]

    if not pending:
        print(f"All {len(records)} utterances already completed in {out_path}")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0

    with out_path.open("a", encoding="utf-8") as out_fh:
        for start in tqdm(
            range(0, len(pending), batch_size),
            desc=f"Transcribing ({out_path.parent.name})",
        ):
            batch_recs = pending[start : start + batch_size]
            batch_audio = [load_audio(r["audio_path"], target_sr=16000) for r in batch_recs]
            outputs = adapter.transcribe_with_metadata(batch_audio)

            for rec, pred in zip(batch_recs, outputs):
                out_record = {
                    "id": rec["id"],
                    "audio_path": rec["audio_path"],
                    "reference": rec["reference"],
                    "hypothesis": pred["hypothesis"],
                    "dialect": rec.get("dialect") or "unknown",
                    "condition": rec.get("condition") or "unknown",
                    "duration_sec": rec.get("duration_sec", 0.0),
                    "source": rec.get("source", "unknown"),
                }
                for extra_k, extra_v in pred.items():
                    if extra_k != "hypothesis":
                        out_record[extra_k] = extra_v

                out_fh.write(json.dumps(out_record, ensure_ascii=False) + "\n")
                written += 1

            out_fh.flush()

    print(f"Wrote {written} predictions to {out_path} (resumed from {len(completed_ids)} existing)")
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Run zero-shot ASR baseline inference.")
    parser.add_argument(
        "--model",
        required=True,
        choices=sorted(MODEL_ALIASES),
        help="Baseline model alias or Hugging Face model ID.",
    )
    parser.add_argument("--manifest", type=Path, required=True, help="Input test manifest JSONL")
    parser.add_argument("--out", type=Path, required=True, help="Output predictions JSONL")
    parser.add_argument("--batch-size", type=int, default=8, help="Inference batch size")
    parser.add_argument("--limit", type=int, default=None, help="Process at most N utterances")
    parser.add_argument("--device", default="auto", help="Torch device (auto, cpu, cuda, cuda:0)")
    args = parser.parse_args()

    device = resolve_device(args.device)
    print(f"Loading model {args.model} on device={device}...")
    adapter = build_adapter(args.model, device=device)
    run_inference(
        adapter=adapter,
        manifest_path=args.manifest,
        out_path=args.out,
        batch_size=args.batch_size,
        limit=args.limit,
    )


if __name__ == "__main__":
    main()


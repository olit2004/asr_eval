# Phase A Summary: Zero-Shot Afaan Oromo ASR Baselines

- **Normalizer Version:** `1.1` (`keep_digits=True`, Qubee-safe: preserves `a-z`, `0-9`, space, and word-internal *hudhaa* `'`)
- **Test Sets (Frozen):**
  - **Sagalee** (`turiabu/Sagalee`, `test` split): `1,178` utterances (`2.4089 h`), dialect-labeled (`Wallagga-Maccaa`, `Arsii-Baale`, `Giddugala/Shawaa-Tuulama`). Out-of-domain for all baselines.
  - **WAXAL** (`google/WaxalNLP`, `orm_asr` `test` split): `3,782` utterances (`18.2547 h`), speaker-disjoint. In-domain for `badrex/Ethio-ASR-oromo`.
  - Checksums: `results/phase_a/MANIFESTS.sha256`

---

## Overall Comparison (Corpus-Level)

| Dataset | Model | n | Hours | WER (%) | CER (%) | Sub (%) | Del (%) | Ins (%) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Sagalee** | `badrex/Ethio-ASR-oromo` | 1,178 | 2.4089 | **30.99** | **6.54** | 24.62 | 2.77 | 3.60 |
| **Sagalee** | `facebook/mms-1b-all` (`orm`) | 1,178 | 2.4089 | **39.34** | **8.91** | 31.76 | 4.65 | 2.93 |
| **WAXAL** | `badrex/Ethio-ASR-oromo` | 3,782 | 18.2547 | **24.39** | **6.09** | 19.76 | 2.69 | 1.94 |
| **WAXAL** | `facebook/mms-1b-all` (`orm`) | 3,782 | 18.2547 | **32.03** | **7.64** | 26.36 | 4.11 | 1.55 |

---

## Sagalee Per-Dialect Breakdown

| Dialect | n | Hours | Ethio-ASR WER / CER (%) | MMS-1B (`orm`) WER / CER (%) |
| :--- | ---: | ---: | ---: | ---: |
| `Giddugala/Shawaa-Tuulama` | 213 | 0.4480 | 25.35 / 4.76 | 30.10 / 4.91 |
| `Arsii-Baale` | 429 | 0.8758 | 31.76 / 7.63 | 39.53 / 9.08 |
| `Wallagga-Maccaa` | 536 | 1.0851 | 32.39 / 6.23 | 42.60 / 10.20 |

---

## Key Findings

1. **CTC Baselines & In-Domain vs. Out-of-Domain Gap:**
   `badrex/Ethio-ASR-oromo` (trained on WAXAL) outperforms `facebook/mms-1b-all` (`orm`) on both test sets (`24.39%` vs. `32.03%` WER on WAXAL; `30.99%` vs. `39.34%` WER on Sagalee). Both models degrade by ~6.6–7.3 WER points when moving from WAXAL to unseen Sagalee speech.
2. **Agglutinative Error Profile (WER vs. CER):**
   Across all four runs, substitutions account for ~80% of word errors (`19.76%–31.76%`), while CER remains 4–5× lower (`6.09%–8.91%`). Small character/suffix errors penalize entire words under WER, confirming CER is essential for tracking acoustic progress.
3. **Dialectal Variation:**
   Both models perform strongest on `Giddugala/Shawaa-Tuulama` and weakest on `Wallagga-Maccaa` and `Arsii-Baale`, indicating dialectal coverage gaps to target during Phase B fine-tuning.
4. **Zero-Shot Whisper (`openai/whisper-large-v3`):**
   A 10-utterance smoke test on Sagalee (`results/phase_a/sagalee/whisper_large_v3/smoke_test.jsonl`) confirmed that Whisper has no `orm` language token and fails zero-shot—auto-detecting wrong scripts (Arabic, Sinhala with repetition loops, Georgian, Gujarati) or phonetic Latin. Full-corpus Whisper inference was therefore skipped for Phase A; fine-tuning is required for Seq2Seq on Afaan Oromo.

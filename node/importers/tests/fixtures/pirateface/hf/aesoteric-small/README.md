---
license: mit
library_name: basalt
base_model:
  - deepseek-ai/DeepSeek-V4.1-Flash-1214
  - beamster/DeepSeek-V4.1-Flash-1214-Sushi-STQ-2.7bpw
  - mixture88/DeepSeek-V4.1-Flash-1214-STQ-2.5-Basalt
base_model_relation: quantized
pipeline_tag: image-text-to-text
tags:
  - deepseek
  - deepseek_v41
  - moe
  - basalt
  - stq
  - quantized
  - ampere
  - hopper
  - blackwell
  - local-inference
  - vision
  - tool-calling
  - uncensored
  - abliterated
---

# DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt

**A stock, unmodified 2.724 bpw dynamic STQ (`pair1`) `.basalt` v2 pack of [`deepseek-ai/DeepSeek-V4.1-Flash-1214`](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214) with lossless native `MXFP8` Engram, `1214` vision + DSpark + parallel tool calling, and an optional zero-noise FP32 runtime abliteration edit — built for local serving on NVIDIA Ampere, Hopper, and Blackwell GPUs with [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt).**

Unlike pre-mutated quant packs, `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt` (`379.08 GiB` / `407.03 GB`) keeps the base `1214` weights **100% read-only and unmodified on disk**. Uncensored serving is enabled live at runtime in exact FP32 via [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt)'s `--proj-edit` hook ([`aesoteric-labs/basalt#12`](https://github.com/aesoteric-labs/basalt/pull/12)) using the bundled `abliteration-edit.npz` (`41,780` bytes) — eliminating double-quantization noise and letting you toggle stock vs. uncensored behavior with a single CLI flag.

> This quant pack and [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt) are local-serving builds closely related to what powers [Aesoteric](https://aesoteric.ai). Want instant 1M-context unrestricted API access without downloading ~379 GiB or provisioning GPUs? Try [aesoteric.ai](https://aesoteric.ai).

## What's Included

| File | Size | SHA-256 | Role |
|---|---:|---|---|
| `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt` | `407,031,028,871` bytes (`379.08 GiB`) | See [Verified Section Pins](#verified-section-pins) | Stock, unmodified read-only `.basalt` v2 pack (`1214`) |
| `abliteration-edit.npz` | `41,780` bytes | `e87d7e146be0a6ef1d380fdc4f2e86f3f0599d5d4113c7ae8de460234b549346` | Optional rank-2 refusal-subspace edit from [`Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated`](https://huggingface.co/Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated) (`ba0f08cb`), applied live in FP32 via `--proj-edit` |

### Pack Composition (`DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt`)

| Component | Representation | Size | Source |
|---|---|---:|---|
| Routed experts (`40 × 384 = 15,360`) | Dynamic per-layer `STQ pair1` trellis (`2.724 bpw` avg: `10,869` at `2.5 bpw`, `2,098` at `3.0 bpw`, `2,393` at `3.5 bpw`) | `173.02 GiB` | Repacked via `aesoteric-labs/basalt` `tools/convert/stq_pack.py` from [`beamster/DeepSeek-V4.1-Flash-1214-Sushi-STQ-2.7bpw`](https://huggingface.co/beamster/DeepSeek-V4.1-Flash-1214-Sushi-STQ-2.7bpw) (`2c3aeb58`, calibrated on `906,240` tokens of `6pCorpus-1m` with layer-major Hessians; router bijection `min_cos=0.999990`, `max_bias=0.00e+00`) |
| Engram table | Lossless native `MXFP8` (`F8_E4M3_RAW`, streamed from NVMe via `--ple-io direct` by default) | `188.83 GiB` | Bit-identical from [`mixture88/DeepSeek-V4.1-Flash-1214-STQ-2.5-Basalt`](https://huggingface.co/mixture88/DeepSeek-V4.1-Flash-1214-STQ-2.5-Basalt) (`b7fee108`) |
| Dense trunk, routers & norms | `Q8_0` trunk + `BF16` routers + `F32` norms/gates | `8.86 GiB` | Bit-identical from `mixture88` (`b7fee108`) |
| DSpark speculative drafter | `1214` `Q8_0` DSpark | `7.43 GiB` | Bit-identical from `mixture88` (`b7fee108`) |
| Vision projector | `1214` `BF16` vision projector | `0.91 GiB` | Bit-identical from `mixture88` (`b7fee108`) |
| Tokenizer & chat template | `1214` tokenizer & parallel-tool-calling chat template | embedded | Bit-identical from `mixture88` (`b7fee108`) |

### Runtime Output-Projection Edit (`--proj-edit`)

`abliteration-edit.npz` (from [`Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated`](https://huggingface.co/Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated), revision `ba0f08cb4e68773bdff4ec66c58f29501eadf08e`, MIT) is applied on-the-fly in exact FP32 by `--proj-edit` ([`aesoteric-labs/basalt#12`](https://github.com/aesoteric-labs/basalt/pull/12)):

- **Zero disk mutation:** the `.basalt` pack remains read-only and bit-exact.
- **Zero double-quantization noise:** avoids dequantizing and re-quantizing dense projections.
- **Instant toggle:** pass `--proj-edit models/abliteration-edit.npz` for uncensored serving, or omit it to serve stock `DeepSeek-V4.1-Flash-1214`.
- **Drop-in edit compatibility:** `--proj-edit` also supports `.safetensors` edit files such as `edit.safetensors` from [`OpenUncensored/DeepSeek-V4.1-Flash-1214-Uncensored`](https://huggingface.co/OpenUncensored/DeepSeek-V4.1-Flash-1214-Uncensored).

## Quick Start

Requires [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt) at commit `6b11f3d` or newer.

### 1. Build [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt)

```bash
git clone https://github.com/aesoteric-labs/basalt.git && cd basalt
```

Pick the CMake configure command matching your GPU architecture:

```bash
# Blackwell RTX PRO 6000 / RTX 5090 (sm_120, default on x86-64)
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=deepseek41

# Hopper H200 (sm_90a)
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=deepseek41 -DCMAKE_CUDA_ARCHITECTURES=90

# Blackwell B200 (sm_100a)
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=deepseek41 -DCMAKE_CUDA_ARCHITECTURES=100

# Ampere RTX A6000 / RTX 3090 (sm_86, via aesoteric-labs/basalt#11)
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=deepseek41 -DCMAKE_CUDA_ARCHITECTURES=86
```

Then compile (this builds `bin/basalt`, `bin/basalt-vision`, and syncs `.venv` automatically; run `uv sync` manually only if you pass `-DBASALT_PYTHON_ENV=OFF`):

```bash
cmake --build build
```

### 2. Download the pack and optional runtime edit

From the `basalt` directory (install the `hf` CLI first via `pip install -U huggingface_hub` or `uv tool install huggingface_hub` if not already installed):

```bash
hf download aesoteric/DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt \
  DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt abliteration-edit.npz \
  --local-dir models
```

*(Omit `abliteration-edit.npz` if you only want stock base weights.)*

### 3. Serve the pack

**Single-GPU Blackwell / Hopper — uncensored (`--proj-edit`) + vision:**

```bash
bin/basalt serve models/DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt \
  --alias deepseek-v4.1-flash-1214 \
  --kv fp8 \
  --max-context 1048576 \
  --max-running 16 \
  --vision dynamic \
  --proj-edit models/abliteration-edit.npz \
  --host 127.0.0.1 \
  --port 8000
```

**Single-GPU — stock base weights (omit `--proj-edit`):**

```bash
bin/basalt serve models/DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt \
  --alias deepseek-v4.1-flash-1214 \
  --kv fp8 \
  --max-context 1048576 \
  --max-running 16 \
  --vision dynamic \
  --host 127.0.0.1 \
  --port 8000
```

**Multi-GPU Ampere (`3× RTX A6000`, `sm_86`, `--gpu-mode peer`) — uncensored + vision:**

```bash
bin/basalt serve models/DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt \
  --alias deepseek-v4.1-flash-1214 \
  --gpu 0,1,2 \
  --gpu-mode peer \
  --kv fp8 \
  --max-context 1048576 \
  --max-running 8 \
  --vision dynamic \
  --proj-edit models/abliteration-edit.npz \
  --host 127.0.0.1 \
  --port 8000
```

*(Engram reads default to `--ple-io direct` so the `188.83 GiB` `MXFP8` Engram table stays on NVMe SSD rather than consuming host RAM. Pass `--ple-io ram` if you have sufficient RAM and want the Engram table locked in memory.)*

### 4. Call the API

The server exposes both OpenAI-compatible (`/v1/chat/completions`) and Anthropic Messages (`/v1/messages`) endpoints:

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "deepseek-v4.1-flash-1214",
    "messages": [{"role": "user", "content": "Explain how --proj-edit avoids double-quantization noise in one sentence."}]
  }'
```

## Measured Performance

Real end-to-end measurements running `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt` on [`aesoteric-labs/basalt@6b11f3d`](https://github.com/aesoteric-labs/basalt/commit/6b11f3d):

| Hardware | Active Memory Layout | Server Capacity & Measured Results |
|---|---|---|
| **1× RTX PRO 6000 Blackwell** (`96 GiB` GDDR7 + `214 GiB` RAM, `sm_120`) | `183.3 GiB` unique active (`75.4 GiB` VRAM + `107.9 GiB` RAM, `0%` SSD spill) | Configured for `1,048,576` ctx × `16` slots (`--kv fp8`). Single-stream (`c=1`), short-context prompts, warm expert cache, DSpark default `--spec 8`, `--proj-edit` active: **`100.6 tok/s`** coding decode (`temp=0.2`, `acc=83%`), **`94.7 tok/s`** 4-way parallel tool calling (`temp=0.0`, `4/4` in 1 turn), `--vision dynamic` **PASS**, `0/1` security/SQLi refusal smoke probe with `--proj-edit` (see upstream [`Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated`](https://huggingface.co/Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated) for full held-out refusal benchmarks: `2.5%` in chat and thinking modes) |
| **3× RTX A6000 Ampere** (`144 GiB` VRAM + `503 GiB` RAM, `sm_86`, `--gpu-mode peer`) | `183.3 GiB` unique active (`~89 GiB` across 2 peer GPUs at `3,980` experts each + `83.9 GiB` RAM + `~10.4 GiB` dense/DSpark on GPU 0, plus `35.7 GiB` hot-expert cache copies on primary GPU; `0%` SSD spill) | Configured for `1,048,576` ctx × `8` slots (`--kv fp8`, `--vision dynamic`, `--proj-edit`), functional smoke **PASS** |

## Hardware Requirements

- **GPU:** NVIDIA Ampere (`sm_86` — e.g. RTX A6000 / RTX 3090 via [`aesoteric-labs/basalt#11`](https://github.com/aesoteric-labs/basalt/pull/11)), Hopper (`sm_90a` — H200), or Blackwell (`sm_100a` — B200, `sm_120` — RTX PRO 6000 / RTX 5090, `sm_121` — DGX/RTX Spark).
- **Memory:** `~183.3 GiB` combined VRAM + host RAM keeps all active non-Engram weights resident with `0%` SSD spill (e.g., `1× 96 GiB` GPU + `192–256 GiB` RAM, or `3× 48 GiB` GPUs + `128+ GiB` RAM).
- **Storage:** `~379.1 GiB` (`~407.1 GB`) fast NVMe SSD (Engram streams directly from SSD via `--ple-io direct`).

## Verified Section Pins

Integrity hashes for `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt` (`407,031,028,871` bytes):

| Section / File | SHA-256 |
|---|---|
| `header` (first 64 KiB) | `f2620c194af3c49032374caa3289e7baa03c870c8badb37b5e96c34b24e14d31` |
| `gguf` section | `a5a449ddaac764550d66c2442a1fed1ebef6e127476edab8e69cc84a4c7fcb59` |
| `experts` section | `9cab01eaf1d4388e53546006def52418361163002eeb3c3bd6277819dd88e12b` |
| `engram` section | `add93bda4b96a9453587ae7bd55b3db07786447585d488779546fb4095803d54` |
| `abliteration-edit.npz` (`41,780` bytes) | `e87d7e146be0a6ef1d380fdc4f2e86f3f0599d5d4113c7ae8de460234b549346` |

## Safety & Responsible Use

- The `.basalt` pack (`DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt`) contains **unmodified** quantized weights from `deepseek-ai/DeepSeek-V4.1-Flash-1214` and preserves its default refusal behavior when run without `--proj-edit`.
- Enabling `--proj-edit models/abliteration-edit.npz` suppresses refusal behavior at runtime. Users and operators who enable `--proj-edit` are solely responsible for applying appropriate system-level guardrails, output filtering, access controls, and legal compliance for their deployment context.

## Attribution & License

Distributed under the MIT License (see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE) for full upstream attribution).

- **Base model:** [`deepseek-ai/DeepSeek-V4.1-Flash-1214`](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214) (MIT License).
- **Calibrated STQ (`pair1`) routed experts & encoder:** [`beamster/DeepSeek-V4.1-Flash-1214-Sushi-STQ-2.7bpw`](https://huggingface.co/beamster/DeepSeek-V4.1-Flash-1214-Sushi-STQ-2.7bpw) (`2c3aeb58015b341efa5cb3a315cf5ec20840133f`) and [`beamivalice/sushi`](https://github.com/beamivalice/sushi) (MIT License).
- **Non-expert `.basalt` sections (`MXFP8` Engram, `Q8_0` trunk, `BF16` routers & vision projector, `Q8_0` DSpark, tokenizer & chat template):** [`mixture88/DeepSeek-V4.1-Flash-1214-STQ-2.5-Basalt`](https://huggingface.co/mixture88/DeepSeek-V4.1-Flash-1214-STQ-2.5-Basalt) (`b7fee10853a1e03eaf7fe7551f7b75ec52e67d29`, MIT License).
- **Optional runtime refusal-subspace edit (`abliteration-edit.npz`):** [`Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated`](https://huggingface.co/Piecrust/DeepSeek-V4.1-Flash-1214-Abliterated) (`ba0f08cb4e68773bdff4ec66c58f29501eadf08e`, MIT License).
- **Basalt format, repacker & runtime:** [`jesdga95/basalt`](https://github.com/jesdga95/basalt) and [`aesoteric-labs/basalt`](https://github.com/aesoteric-labs/basalt) (`6b11f3d`, MIT License).

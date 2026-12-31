# Kaggle runs for the generator

Everything here runs on Kaggle (GPU T4 x2, fp16); nothing trains locally. The notebook is
`sft_qwen.ipynb`. Steps for you:

## 1. Upload the training data (once)

1. On your Mac: `uv run querydatabase generator export` (writes `data/sft/train.jsonl` and
   `data/sft/validation.jsonl`; synthetic and TPC-H data only).
2. kaggle.com → Datasets → New Dataset → upload both files, title `querydatabase-sft`,
   visibility **Private** → Create.

## 2. fp16 smoke test (about 10 minutes; passed 2026-12-30, 20 steps, loss 0.147, no overflow)

1. kaggle.com → Code → New Notebook → File → Import Notebook → `kaggle/sft_qwen.ipynb`.
2. Right panel: Accelerator **GPU T4 x2**, Internet **on**, Add Input → your
   `querydatabase-sft` dataset.
3. In the first code cell set `RUN = "smoke"`, then Run All.
4. Pass: the training cell ends with `finished: True` and no `fp16 overflow` error. Send me
   the printed eval losses.

## 3. Training run, interrupted on purpose to prove resume

1. Set `RUN = "train"` and `STOP_AT_STEP = 100`. Click **Save Version** → **Save & Run All
   (Commit)**. This runs in the background; the browser can close.
2. When it finishes, its output holds `sft/checkpoint-100` and `run.json`
   (`finished: false`).
3. Edit the notebook: set `STOP_AT_STEP = None`, Add Input → Notebook Output → the version
   you just ran. Save Version → Save & Run All again. The training cell should print
   `resuming from .../checkpoint-100` and continue from step 100, not 0.
4. This second run trains to the end (about 560 steps) and then exports. The smoke test ran at about 1 example per second on one T4, so expect about 3 hours of training plus 15 minutes of export.

## 4. Download

From the finished version's Output tab, download into `models/` on your Mac:
`base-q4_k_m.gguf`, `finetuned-q4_k_m.gguf`, `finetuned-f16.gguf`, `gguf_sha256.json` and
`run.json` (the `models/` folder is ignored by git). Then tell me, and I score them locally.

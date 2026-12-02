"""Offline PEFT LoRA fine-tuning entry point for Market Intelligence briefs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def train_adapter(
    *,
    dataset_path: Path,
    base_model: str,
    output_dir: Path,
    epochs: int = 2,
) -> dict[str, Any]:
    """Train a LoRA adapter from a JSONL snapshot-to-brief dataset."""
    try:
        from datasets import load_dataset  # type: ignore[import-not-found]
        from peft import LoraConfig, TaskType, get_peft_model  # type: ignore[import-not-found]
        from transformers import (  # type: ignore[import-not-found]
            AutoModelForCausalLM,
            AutoTokenizer,
            Trainer,
            TrainingArguments,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Install optional training dependencies (transformers, peft, datasets) "
            "in an offline training environment before running train_lora.py."
        ) from exc

    ds = load_dataset("json", data_files=str(dataset_path), split="train")
    tokenizer = AutoTokenizer.from_pretrained(base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def _tokenize(batch: dict[str, Any]) -> dict[str, Any]:
        texts = [
            f"Snapshot:\n{json.dumps(inp)}\n\nBrief:\n{json.dumps(out)}"
            for inp, out in zip(batch["input"], batch["output"], strict=True)
        ]
        toks: dict[str, Any] = tokenizer(
            texts, truncation=True, max_length=1024, padding="max_length"
        )
        toks["labels"] = toks["input_ids"].copy()
        return toks

    tokenized = ds.map(_tokenize, batched=True, remove_columns=ds.column_names)
    model = AutoModelForCausalLM.from_pretrained(base_model)
    lora_cfg = LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=8,
        lora_alpha=16,
        lora_dropout=0.05,
        target_modules=["q_proj", "v_proj"],
    )
    peft_model = get_peft_model(model, lora_cfg)
    args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=epochs,
        per_device_train_batch_size=2,
        save_strategy="epoch",
        logging_steps=10,
        report_to=[],
    )
    trainer = Trainer(model=peft_model, args=args, train_dataset=tokenized)
    trainer.train()
    peft_model.save_pretrained(str(output_dir))
    return {"base_model": base_model, "output_dir": str(output_dir), "rows": len(ds)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Train Market Intelligence LoRA adapter.")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-7B-Instruct")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=2)
    args = parser.parse_args()
    summary = train_adapter(
        dataset_path=args.dataset,
        base_model=args.base_model,
        output_dir=args.output_dir,
        epochs=args.epochs,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

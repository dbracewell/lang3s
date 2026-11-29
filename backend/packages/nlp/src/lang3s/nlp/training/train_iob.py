import json
import random
from typing import Any

import click

from .iob import CachedSamples, IObTrainer, TokenClassificationParams, TokenDataset
from .trainer import TrainerParams, pydantic_options

cache: CachedSamples | None = None


def run_trial(cfg, trial_id, parameters: dict[str, Any], dataset, val_dataset):
    global cache
    params = TokenClassificationParams(**parameters)
    params = params.model_dump()
    params["learning_rate"] = cfg["lr"]
    params["num_attention_heads"] = cfg["heads"]
    params["dropout"] = cfg["dropout"]
    params["lora_rank"] = cfg["lora_rank"]
    params["dora_rank"] = cfg["dora_rank"]
    params["num_epochs"] = 5
    params["use_attention"] = True
    params["use_adapter"] = True
    params["window_radius"] = cfg["radius"]
    params["is_trial"] = True
    # Keep the trial splits aligned with the final run so hyper-parameter search never sees its test split.
    params["test_split"] = parameters.get("test_split", 0.1)

    trainer = IObTrainer(
        name="test",
        annotation_type="test",
        **params,
        train_dataset=dataset,
        val_dataset=val_dataset,
        cached_samples=cache,
    )
    trainer.train()

    if cache is None:
        cache = trainer.cached_samples

    result = trainer.eval_one_epoch()
    f1 = result["span_f1"]
    print(f"[Trial {trial_id}] SpanF1={f1:.4f}  cfg={cfg}\n")
    return f1, params


def random_search(dataset: TokenDataset, val_dataset: TokenDataset | None, parameters: dict[str, Any], n_trials=15):
    search_space = {
        "lora_rank": [4, 6, 8, 10],
        "dora_rank": [8, 12, 16],
        "radius": [2, 3],
        "heads": [2, 4],
        "dropout": [0.05, 0.1, 0.15],
        "lr": [1e-4, 2e-4, 3e-4],
    }

    keys = list(search_space.keys())
    best = None
    seen = set()

    for t in range(1, n_trials + 1):
        while True:
            cfg = {k: random.choice(search_space[k]) for k in keys}
            cfg_str = ", ".join(f"{k}={v}" for k, v in sorted(cfg.items(), key=lambda x: x[0]))
            if cfg_str not in seen:
                seen.add(cfg_str)
                break
        print(f"[Trial {t}] config={{{cfg_str}}}")
        result = run_trial(cfg, t, parameters, dataset, val_dataset)

        if best is None or result[0] > best[0]:
            best = result

    print("\nBEST CONFIG:", best)
    best_params = best[1]  # type: ignore
    best_params["is_trial"] = False
    best_params["num_epochs"] = parameters["num_epochs"]
    return best_params


def read_conll_file(path: str) -> list[tuple[list[str], list[str]]]:
    sentences = []
    tokens, labels = [], []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                if len(tokens) > 0:
                    sentences.append((tokens, labels))
                    tokens, labels = [], []
            else:
                splits = line.split()
                token, label = splits[0], splits[-1]
                tokens.append(token)
                labels.append(label)

        if len(tokens) > 0:
            sentences.append((tokens, labels))

    return sentences


@click.command()
@pydantic_options(TrainerParams, TokenClassificationParams)
@click.option(
    "--auto-config/--no-auto-config",
    default=False,
    show_default=True,
    help="Automatically determine hyperparameters.",
)
@click.option(
    "--auto-config-trials",
    type=int,
    default=5,
    show_default=True,
    help="Number of trials to run when searching for hyperparameters.",
)
def main(auto_config: bool, auto_config_trials: int, **parameters: Any) -> None:
    """Train a token classifier."""
    trainer_params = TrainerParams(**parameters)
    train_dataset = TokenDataset(read_conll_file(trainer_params.train_data))
    val_dataset = None
    if trainer_params.val_data is not None:
        val_sentences = read_conll_file(trainer_params.val_data)
        train_labels = set(train_dataset.label2idx.keys())
        val_labels = {label for _, labels in val_sentences for label in labels}
        if val_labels.difference(train_labels):
            print("Labels do not match")
            print("Train labels:", train_labels)
            print("Val labels:", val_labels)
            print("Missing labels:", val_labels.difference(train_labels))
            raise SystemExit(1)
        val_dataset = TokenDataset(val_sentences, label2idx=train_dataset.label2idx)

    print("Train data size:", len(train_dataset))
    if val_dataset is not None:
        print("Val data size:", len(val_dataset))

    if auto_config:
        best_parameters = random_search(train_dataset, val_dataset, parameters, n_trials=auto_config_trials)
        with open(f"{trainer_params.name}_best_parameters.json", "w") as f:
            json.dump(best_parameters, f, indent=2)
        parameters.update(best_parameters)

    trainer = IObTrainer(train_dataset=train_dataset, val_dataset=val_dataset, **parameters)
    trainer.train()


if __name__ == "__main__":
    main()

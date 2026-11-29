import itertools
import sys
from collections import Counter
from typing import Any, cast

import seqeval.metrics
import torch
from more_itertools import flatten
from sklearn.metrics import precision_recall_fscore_support
from torch.utils.data import DataLoader, Dataset, Subset
from tqdm import tqdm
from transformers import (
    get_cosine_schedule_with_warmup,
    get_linear_schedule_with_warmup,
)

from lang3s.nlp.pipeline.heavy_tagger.heads import TokenClassificationHead
from lang3s.nlp.pipeline.heavy_tagger.task import (
    TokenClassificationParams,
    repair_bio_seq,
)
from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType

from .trainer import SPLIT_SEED, Lang3sDataset, Trainer, held_out_sizes, logger


def token_classification_collate(batch):
    texts = [sample["text"] for sample in batch]
    labels = [sample["label"] for sample in batch]
    return {
        "text": texts,
        "label": labels,
    }


class _CachedTokenDataset(Dataset[dict[str, Any]]):
    def __init__(self, samples: list[dict[str, Any]]):
        self.samples = samples

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self.samples[idx]


def _cached_token_collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
    max_t = max(item["embeddings"].shape[0] for item in batch)
    hidden_dim = batch[0]["embeddings"].shape[1]
    bsz = len(batch)

    embeddings = torch.zeros((bsz, max_t, hidden_dim), dtype=torch.float32)
    labels = torch.full((bsz, max_t), fill_value=-100, dtype=torch.long)
    mask = torch.zeros((bsz, max_t), dtype=torch.bool)

    for b, item in enumerate(batch):
        seq_len = item["embeddings"].shape[0]
        embeddings[b, :seq_len] = item["embeddings"]
        labels[b, :seq_len] = item["labels"]
        mask[b, :seq_len] = True

    return {
        "embeddings": embeddings,
        "labels": labels,
        "mask": mask,
        "word_ids": [item["word_ids"] for item in batch],
        "text": [item["text"] for item in batch],
        "label": [item["label"] for item in batch],
    }


class TokenDataset(Lang3sDataset):
    def __init__(
        self,
        sentences: list[tuple[list[str], list[str]]],
        label2idx: dict[str, int] | None = None,
    ):
        super().__init__()
        self.sentences: list[tuple[list[str], list[str]]] = sentences
        if label2idx is not None:
            self.label2idx = dict(label2idx)
        else:
            all_labels = set()
            for sentence in self.sentences:
                for label in sentence[1]:
                    all_labels.add(label)
            all_labels = sorted(all_labels)
            if "O" in all_labels:
                all_labels.remove("O")
                all_labels = ["O"] + all_labels
            all_b = [tag[2:] for tag in all_labels if tag.startswith("B")]
            for tag in all_b:
                i_tag = f"I-{tag}"
                if i_tag not in all_labels:
                    all_labels.append(i_tag)

            self.label2idx = {lbl: idx for idx, lbl in enumerate(all_labels)}
        self.idx2label = {v: k for k, v in self.label2idx.items()}

    def __len__(self):
        return len(self.sentences)

    def __getitem__(self, idx: int):
        tokens, labels = self.sentences[idx]
        return {"text": tokens, "label": labels}


# (train, validation, test) precomputed samples; test is None when there is no test split.
CachedSamples = tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]] | None]


class IObTrainer(Trainer):
    clf_params: TokenClassificationParams

    def __init__(self, **kwargs):
        self.cached_samples: CachedSamples | None = kwargs.get("cached_samples")
        super().__init__(task_type=TaskType.TOKEN, **kwargs)
        self.pad_label = "O"
        self.scheduler_name = kwargs.get("scheduler_name", "cosine")
        self.warmup_ratio = kwargs.get("warmup_ratio", 0.15)

    def _create_clf_params(self, **kwargs) -> TokenClassificationParams:
        return TokenClassificationParams(
            **self.params,
        )

    def _create_clf(self) -> torch.nn.Module:
        return TokenClassificationHead(
            hidden_size=self.embedding_dim,
            num_labels=self.num_labels,
            weights=self.weights if self.clf_params.use_class_weights else None,
            idx2label=self.idx2label,
            **self.clf_params.model_dump(),
        )

    def _precompute_samples(self, dataloader: DataLoader) -> list[dict[str, Any]]:
        samples: list[dict[str, Any]] = []
        for batch in dataloader:
            sentences = batch["text"]
            gold_labels = batch["label"]
            emb_result = self.embedder(
                sentences,
                is_split_into_words=True,
            )
            padded_embeddings, padded_mask = emb_result.padded_token_embeddings_with_mask()
            word_ids_list = [m.word_ids for m in emb_result.mapping]

            for b, (word_ids, gold_seq) in enumerate(zip(word_ids_list, gold_labels)):
                seq_len = int(padded_mask[b].sum())
                emb = torch.from_numpy(padded_embeddings[b, :seq_len].copy()).type(torch.float32)
                aligned_labels = torch.full((seq_len,), fill_value=-100, dtype=torch.long)

                prev_word = None
                for sub_idx, word_id in enumerate(word_ids):
                    if sub_idx >= seq_len:
                        break
                    if word_id is None:
                        continue
                    if word_id != prev_word:
                        aligned_labels[sub_idx] = self.label2idx[gold_seq[word_id]]
                    prev_word = word_id

                samples.append(
                    {
                        "embeddings": emb,
                        "labels": aligned_labels,
                        "word_ids": word_ids,
                        "text": sentences[b],
                        "label": gold_seq,
                    }
                )
        return samples

    def prepare_data(self):
        carve_test = self.test_dataset is None
        val_size, test_size = held_out_sizes(
            len(self.train_dataset),
            self.validation_split,
            self.test_split if carve_test else 0.0,
            carve_val=self.val_dataset is None,
        )
        if val_size or test_size:
            perm = torch.randperm(len(self.train_dataset), generator=torch.Generator().manual_seed(SPLIT_SEED)).tolist()
            base_dataset = self.train_dataset
            if test_size:
                self.test_dataset = Subset(base_dataset, perm[:test_size])
            if val_size:
                self.val_dataset = Subset(base_dataset, perm[test_size : test_size + val_size])
            self.train_dataset = Subset(base_dataset, perm[test_size + val_size :])
        raw_train_loader = DataLoader(
            self.train_dataset,
            batch_size=self.batch_size,
            shuffle=False,
            collate_fn=token_classification_collate,
        )
        raw_val_loader = DataLoader(
            self.val_dataset,
            batch_size=self.batch_size,
            shuffle=False,
            collate_fn=token_classification_collate,
        )

        labels = []
        for idx in range(len(self.train_dataset)):
            sample = cast(dict[str, Any], self.train_dataset[idx])
            labels.append(sample["label"])

        weights = []
        label_counts = Counter(label for sent in labels for label in sent)
        num_labels = self.num_labels
        total = sum(label_counts.values())
        for idx in range(num_labels):
            lbl = self.idx2label[idx]
            freq = label_counts.get(lbl, 0) / max(1, total)
            w = 1.0 / (freq + 1e-8)
            weights.append(w)

        weights = torch.tensor(weights, device=self.device, dtype=torch.float32)
        self.weights = weights / weights.mean()

        if self.cached_samples is not None:
            train_samples, val_samples, test_samples = self.cached_samples
        else:
            logger.info("Precomputing token embeddings...")
            train_samples = self._precompute_samples(raw_train_loader)
            val_samples = self._precompute_samples(raw_val_loader)
            test_samples = None
            self.cached_samples = (train_samples, val_samples, test_samples)
            logger.info("Completed")
        if test_samples is None and self.test_dataset is not None and not self.is_trial:
            # Trials never run the final evaluation, so only a final run embeds the test split.
            raw_test_loader = DataLoader(
                self.test_dataset,
                batch_size=self.batch_size,
                shuffle=False,
                collate_fn=token_classification_collate,
            )
            test_samples = self._precompute_samples(raw_test_loader)
            self.cached_samples = (train_samples, val_samples, test_samples)
        self.train_dataloader = DataLoader(
            _CachedTokenDataset(train_samples),
            batch_size=self.batch_size,
            shuffle=True,
            collate_fn=_cached_token_collate,
        )
        self.val_dataloader = DataLoader(
            _CachedTokenDataset(val_samples),
            batch_size=self.batch_size,
            shuffle=False,
            collate_fn=_cached_token_collate,
        )
        if test_samples is not None:
            self.test_dataloader = DataLoader(
                _CachedTokenDataset(test_samples),
                batch_size=self.batch_size,
                shuffle=False,
                collate_fn=_cached_token_collate,
            )

    def _train_impl(self):

        optimizer = torch.optim.AdamW(self.clf.parameters(), lr=self.lr, weight_decay=0.01)
        num_training_steps = len(self.train_dataloader) * self.num_epochs
        num_warmup_steps = int(num_training_steps * self.warmup_ratio)
        if self.scheduler_name == "linear":
            scheduler = get_linear_schedule_with_warmup(
                optimizer,
                num_warmup_steps=num_warmup_steps,
                num_training_steps=num_training_steps,
            )
        else:
            scheduler = get_cosine_schedule_with_warmup(
                optimizer,
                num_warmup_steps=num_warmup_steps,
                num_training_steps=num_training_steps,
            )

        best_span_f1 = float("-inf")
        best_token_f1 = float("-inf")
        best_score = float("-inf")
        patience_counter = 0
        self.best_model = None

        epoch = 0
        for epoch in tqdm(range(self.num_epochs), disable=not self.is_trial):
            self.train_one_epoch(
                optimizer=optimizer,
                scheduler=scheduler,
            )

            metrics = self.eval_one_epoch()
            span_f1 = metrics["span_f1"]
            token_f1 = metrics["token_f1"]

            # Early stopping on span-level F1
            score = 2 * span_f1 + token_f1
            # if span_f1 > best_span_f1 + 1e-4 or token_f1 > best_token_f1 + 1e-4:
            if score > best_score + 1e-4:
                logger.info(
                    f"\nSpan-F1 {best_span_f1:.4f} => {span_f1:.4f}\n"
                    f"Token-F1 {best_token_f1:.4f} => {token_f1:.4f}\nSaving model..."
                )
                best_span_f1 = max(best_span_f1, span_f1)
                best_token_f1 = max(best_token_f1, token_f1)
                best_score = score
                patience_counter = 0
                self.best_model = {k: v.detach().cpu().clone() for k, v in self.clf.state_dict().items()}
            else:
                patience_counter += 1
                logger.info(f"No improvement in span-F1.Patience {patience_counter}/{self.patience}")
                if patience_counter >= self.patience:
                    logger.info("Early stopping triggered on span-level F1.")
                    break

            if not self.is_trial:
                metrics["best_span_f1"] = best_span_f1
                metrics["best_token_f1"] = best_token_f1
                self.print_metrics(metrics, epoch)

        return epoch

    def eval_one_epoch(self, dataloader: DataLoader | None = None) -> dict[str, Any]:
        dataloader = dataloader if dataloader is not None else self.val_dataloader
        self.clf.eval()
        total_loss = 0.0
        all_gold: list[list[str]] = []
        all_pred: list[list[str]] = []
        all_text: list[list[str]] = []

        with torch.no_grad():
            batch: dict[str, Any]
            for batch in tqdm(
                dataloader,
                total=len(dataloader),
                disable=self.is_trial,
                desc="Evaluating",
            ):
                emb = batch["embeddings"].to(self.device)
                aligned_labels = batch["labels"].to(self.device)
                mask = batch["mask"].to(self.device)
                word_ids_batch = batch["word_ids"]

                # Forward pass — return_logits includes raw logits
                logits, loss = self.clf(
                    hidden=emb,
                    labels=aligned_labels,
                    mask=mask,
                    return_logits=True,
                )
                total_loss += loss.item()

                # Realign predictions + gold to word-level using embedder mapping
                sentences = batch["text"]
                gold_labels_batch = batch["label"]

                full_pred = logits.argmax(dim=-1).tolist()  # (B, T)

                for b, word_ids in enumerate(word_ids_batch):
                    full_pred_ids = full_pred[b]
                    restored_labels = []
                    prev_wid = None
                    for tid, wid in enumerate(word_ids):
                        if wid is None or wid == prev_wid:
                            continue
                        else:
                            restored_labels.append(self.idx2label[full_pred_ids[tid]])
                        prev_wid = wid

                    all_pred.append(repair_bio_seq(restored_labels))

                all_text.extend(sentences)
                all_gold.extend([repair_bio_seq(lbls) for lbls in gold_labels_batch])

        avg_loss = total_loss / max(1, len(dataloader))
        s_prec = seqeval.metrics.precision_score(all_gold, all_pred)
        s_rec = seqeval.metrics.recall_score(all_gold, all_pred)
        s_f1 = seqeval.metrics.f1_score(all_gold, all_pred)
        t_prec, t_rec, t_f1, _ = precision_recall_fscore_support(
            list(flatten(all_gold)),
            list(flatten(all_pred)),
            average="macro",
            zero_division=0,
        )

        return {
            "loss": avg_loss,
            "span_precision": s_prec,
            "span_recall": s_rec,
            "span_f1": s_f1,
            "token_precision": t_prec,
            "token_recall": t_rec,
            "token_f1": t_f1,
            "sample_text": all_text[:5],
            "sample_gold": all_gold[:5],
            "sample_pred": all_pred[:5],
        }

    def print_metrics(self, metrics: dict[str, Any], epoch=-1, file=None, split_name: str = "validation"):
        file = file if file is not None else sys.stdout
        loss = metrics["loss"]
        best_span_f1 = metrics.get("best_span_f1", metrics["span_f1"])
        best_token_f1 = metrics.get("best_token_f1", metrics["token_f1"])
        span_precision = metrics["span_precision"]
        span_recall = metrics["span_recall"]
        span_f1 = metrics["span_f1"]
        token_precision = metrics["token_precision"]
        token_recall = metrics["token_recall"]
        token_f1 = metrics["token_f1"]
        sample_text = metrics["sample_text"]
        sample_gold = metrics["sample_gold"]
        sample_pred = metrics["sample_pred"]
        if epoch >= 0:
            print(f"\n===== EPOCH {epoch + 1} RESULTS =====", file=file)
        else:
            print(f"\n===== FINAL {split_name.upper()} RESULTS =====", file=file)
        print(f"     Loss: {loss:.4f}", file=file)
        print("-------------------------------", file=file)
        print(f" Token P: {token_precision:.4f}", file=file)
        print(f" Token R: {token_recall:.4f}", file=file)
        print(f"Token F1: {token_f1:.4f} (best: {best_token_f1:.4f})", file=file)
        print("-------------------------------", file=file)
        print(f" Span P: {span_precision:.4f}", file=file)
        print(f" Span R: {span_recall:.4f}", file=file)
        print(f"Span F1: {span_f1:.4f} (best: {best_span_f1:.4f})", file=file)
        print("\n--- SAMPLE PREDICTIONS ---", file=file)
        for tokens, gold_seq, pred_seq in zip(sample_text, sample_gold, sample_pred):
            longest_label = max(len(lbl) for lbl in itertools.chain(pred_seq, gold_seq))
            print("Tokens:     ", " ".join(tokens), file=file)
            print(
                "Gold:       ",
                " ".join(f"{lbl:<{longest_label}}" for lbl in gold_seq),
                file=file,
            )
            print(
                "Predicted:  ",
                " ".join(f"{lbl:<{longest_label}}" for lbl in pred_seq),
                file=file,
            )
            print("-" * 80, file=file)

    def train_one_epoch(
        self,
        optimizer: torch.optim.Optimizer,
        scheduler: torch.optim.lr_scheduler.LRScheduler | None = None,
    ):
        self.clf.train()
        total_loss = 0.0

        for batch in tqdm(self.train_dataloader, disable=self.is_trial, desc="  Training"):
            emb = batch["embeddings"].to(self.device)
            labels = batch["labels"].to(self.device)
            mask = batch["mask"].to(self.device)

            _, loss = self.clf(
                hidden=emb,
                labels=labels,
                mask=mask,
            )

            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.clf.parameters(), 5.0)
            optimizer.step()
            if scheduler is not None:
                scheduler.step()

            total_loss += loss.item()

        avg_loss = total_loss / max(1, len(self.train_dataloader))
        return avg_loss

    def prepare_batch(
        self,
        batch,
    ) -> dict[str, Any]:
        sentences = batch["text"]
        gold_labels = batch["label"]
        emb_result = self.embedder(
            sentences,
            is_split_into_words=True,
        )
        padded_embeddings, padded_mask = emb_result.padded_token_embeddings_with_mask()

        embeddings = torch.from_numpy(padded_embeddings).type(torch.float32).to(self.device)
        mask = torch.from_numpy(padded_mask).type(torch.bool).to(self.device)

        B = len(sentences)
        max_T = padded_embeddings.shape[1]

        aligned_labels = torch.full(
            (B, max_T),
            fill_value=-100,
            dtype=torch.long,
            device=self.device,
        )

        word_ids_list = [m.word_ids for m in emb_result.mapping]
        for b, (word_ids, gold_seq) in enumerate(zip(word_ids_list, gold_labels)):
            prev_word = None
            for sub_idx, word_id in enumerate(word_ids):
                if word_id is None:
                    continue
                if word_id != prev_word:
                    aligned_labels[b, sub_idx] = self.label2idx[gold_seq[word_id]]

                prev_word = word_id

        return {
            "embeddings": embeddings,  # [B, T, H]
            "labels": aligned_labels,  # [B, T]
            "mask": mask,  # [B, T]
            "word_ids": word_ids_list,
        }

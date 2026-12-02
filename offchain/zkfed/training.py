"""Local training backends for federated clients.

Two tasks share one small interface (`init_params`, `local_train`,
`evaluate`, `attack_success_rate`):

* `DigitsTask` - softmax regression on the scikit-learn 8x8 digits data set
  (650 parameters). It runs in milliseconds, needs no downloads, and its
  update fits the 1,024-value circuit, so every update can be proven with a
  real Groth16 proof. The end-to-end run and the attack experiments use it.
* `SST2LoRATask` - DistilBERT fine-tuned on SST-2 with rank-4 LoRA adapters on
  the query and value projections of the last two layers plus the classifier
  (26,114 trainable parameters), as described in the proposal. It needs
  PyTorch, transformers, peft, datasets and the Hugging Face Hub, and its
  update needs the circuit built with a larger dimension
  (`DIM=32768 npm run circuit:build`).

Data are split across clients with a Dirichlet distribution over labels
(non-IID), which is the usual setting for federated learning experiments.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Backdoor trigger for the digits task: a bright 2x2 patch in the bottom-right corner.
TRIGGER_PIXELS = [54, 55, 62, 63]
BACKDOOR_TARGET = 0


def dirichlet_split(labels: np.ndarray, num_clients: int, alpha: float, rng: np.random.Generator) -> list[np.ndarray]:
    """Non-IID split: each class is divided among clients with Dirichlet(alpha) proportions."""
    parts: list[list[int]] = [[] for _ in range(num_clients)]
    for cls in np.unique(labels):
        idx = rng.permutation(np.where(labels == cls)[0])
        props = rng.dirichlet(alpha * np.ones(num_clients))
        cuts = (np.cumsum(props) * len(idx)).astype(int)[:-1]
        for client, chunk in enumerate(np.split(idx, cuts)):
            parts[client].extend(chunk.tolist())
    return [np.array(sorted(p), dtype=int) for p in parts]


def add_trigger(x: np.ndarray) -> np.ndarray:
    x = x.copy()
    x[:, TRIGGER_PIXELS] = 1.0
    return x


@dataclass
class ClientData:
    x: np.ndarray
    y: np.ndarray


class DigitsTask:
    """Softmax regression on 8x8 digits (64 features, 10 classes)."""

    num_features = 64
    num_classes = 10

    def __init__(self, num_clients: int, alpha: float = 0.5, seed: int = 0, lr: float = 0.5, epochs: int = 2,
                 batch_size: int = 32, l2: float = 1e-4):
        from sklearn.datasets import load_digits
        from sklearn.model_selection import train_test_split

        digits = load_digits()
        x = digits.data.astype(np.float64) / 16.0
        y = digits.target.astype(int)
        x_tr, self.x_test, y_tr, self.y_test = train_test_split(x, y, test_size=0.25, stratify=y, random_state=seed)
        self.rng = np.random.default_rng(seed)
        split = dirichlet_split(y_tr, num_clients, alpha, self.rng)
        self.clients = [ClientData(x_tr[idx], y_tr[idx]) for idx in split]
        self.lr, self.epochs, self.batch_size, self.l2 = lr, epochs, batch_size, l2

    @property
    def dim(self) -> int:
        return self.num_features * self.num_classes + self.num_classes

    def init_params(self) -> np.ndarray:
        return np.zeros(self.dim)

    def _unpack(self, params: np.ndarray):
        w = params[: self.num_features * self.num_classes].reshape(self.num_features, self.num_classes)
        b = params[self.num_features * self.num_classes :]
        return w, b

    def _logits(self, params: np.ndarray, x: np.ndarray) -> np.ndarray:
        w, b = self._unpack(params)
        return x @ w + b

    def local_train(self, params: np.ndarray, data: ClientData, rng: np.random.Generator) -> np.ndarray:
        """Mini-batch SGD from the global parameters; returns the update (new - old)."""
        w, b = (a.copy() for a in self._unpack(params))
        n = len(data.y)
        if n == 0:
            return np.zeros(self.dim)
        onehot = np.eye(self.num_classes)[data.y]
        for _ in range(self.epochs):
            order = rng.permutation(n)
            for s in range(0, n, self.batch_size):
                bi = order[s : s + self.batch_size]
                xb, yb = data.x[bi], onehot[bi]
                z = xb @ w + b
                z -= z.max(axis=1, keepdims=True)
                p = np.exp(z)
                p /= p.sum(axis=1, keepdims=True)
                g = (p - yb) / len(bi)
                w -= self.lr * (xb.T @ g + self.l2 * w)
                b -= self.lr * g.sum(axis=0)
        return np.concatenate([w.ravel(), b]) - params

    def evaluate(self, params: np.ndarray) -> float:
        pred = self._logits(params, self.x_test).argmax(axis=1)
        return float((pred == self.y_test).mean())

    def attack_success_rate(self, params: np.ndarray) -> float:
        """Share of triggered test images (true label != target) classified as the target."""
        mask = self.y_test != BACKDOOR_TARGET
        pred = self._logits(params, add_trigger(self.x_test[mask])).argmax(axis=1)
        return float((pred == BACKDOOR_TARGET).mean())

    # Poisoned local data used by malicious clients -------------------------
    @staticmethod
    def label_flip(data: ClientData) -> ClientData:
        return ClientData(data.x, 9 - data.y)

    @staticmethod
    def backdoor(data: ClientData, rng: np.random.Generator, fraction: float = 1.0) -> ClientData:
        """Adds triggered copies of the client's images, relabelled to the target class."""
        k = max(1, int(fraction * len(data.y)))
        pick = rng.choice(len(data.y), size=k, replace=False) if len(data.y) else np.array([], dtype=int)
        x_bd = add_trigger(data.x[pick])
        y_bd = np.full(len(pick), BACKDOOR_TARGET)
        return ClientData(np.vstack([data.x, x_bd]), np.concatenate([data.y, y_bd]))


class SST2LoRATask:  # pragma: no cover - needs the Hugging Face Hub and PyTorch
    """DistilBERT + LoRA on SST-2 (the configuration described in the proposal).

    Trainable parameters: rank-4 LoRA on q_lin and v_lin of the last two
    transformer layers (4 x 6,144) plus the classification head (1,538), for
    26,114 values per update.
    """

    def __init__(self, num_clients: int, alpha: float = 0.5, seed: int = 0, samples_per_client: int = 200,
                 epochs: int = 1, lr: float = 5e-4, max_len: int = 64, model_name: str = "distilbert-base-uncased"):
        import torch
        from datasets import load_dataset
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        torch.manual_seed(seed)
        self.rng = np.random.default_rng(seed)
        self.tok = AutoTokenizer.from_pretrained(model_name)
        base = AutoModelForSequenceClassification.from_pretrained(model_name, num_labels=2)
        cfg = LoraConfig(r=4, lora_alpha=8, lora_dropout=0.0, target_modules=["q_lin", "v_lin"],
                         layers_to_transform=[4, 5], modules_to_save=["classifier"])
        self.model = get_peft_model(base, cfg)
        self.names = [n for n, p in self.model.named_parameters() if p.requires_grad]
        self.epochs, self.lr, self.max_len = epochs, lr, max_len

        ds = load_dataset("glue", "sst2")
        train = ds["train"].shuffle(seed=seed).select(range(num_clients * samples_per_client))
        labels = np.array(train["label"])
        split = dirichlet_split(labels, num_clients, alpha, self.rng)
        self.clients = [ClientData(np.array(train["sentence"], dtype=object)[idx], labels[idx]) for idx in split]
        val = ds["validation"]
        self.x_test, self.y_test = np.array(val["sentence"], dtype=object), np.array(val["label"])

    @property
    def dim(self) -> int:
        return int(sum(p.numel() for n, p in self.model.named_parameters() if n in self.names))

    def _get(self) -> np.ndarray:
        ps = dict(self.model.named_parameters())
        return np.concatenate([ps[n].detach().cpu().numpy().ravel() for n in self.names]).astype(np.float64)

    def _set(self, flat: np.ndarray) -> None:
        ps, off = dict(self.model.named_parameters()), 0
        with self.torch.no_grad():
            for n in self.names:
                p = ps[n]
                p.copy_(self.torch.tensor(flat[off : off + p.numel()], dtype=p.dtype).view_as(p))
                off += p.numel()

    def init_params(self) -> np.ndarray:
        return self._get()

    def _batches(self, x, y, bs, shuffle, rng):
        order = rng.permutation(len(y)) if shuffle else np.arange(len(y))
        for s in range(0, len(y), bs):
            i = order[s : s + bs]
            enc = self.tok(list(x[i]), padding=True, truncation=True, max_length=self.max_len, return_tensors="pt")
            yield enc, self.torch.tensor(y[i])

    def local_train(self, params: np.ndarray, data: ClientData, rng: np.random.Generator) -> np.ndarray:
        self._set(params)
        self.model.train()
        opt = self.torch.optim.AdamW([p for p in self.model.parameters() if p.requires_grad], lr=self.lr)
        for _ in range(self.epochs):
            for enc, yb in self._batches(data.x, data.y, 16, True, rng):
                loss = self.model(**enc, labels=yb).loss
                opt.zero_grad()
                loss.backward()
                opt.step()
        return self._get() - params

    def evaluate(self, params: np.ndarray) -> float:
        self._set(params)
        self.model.eval()
        correct = 0
        with self.torch.no_grad():
            for enc, yb in self._batches(self.x_test, self.y_test, 64, False, self.rng):
                correct += int((self.model(**enc).logits.argmax(-1) == yb).sum())
        return correct / len(self.y_test)

    @staticmethod
    def label_flip(data: ClientData) -> ClientData:
        return ClientData(data.x, 1 - data.y)


def make_task(name: str, num_clients: int, seed: int = 0):
    if name == "digits":
        return DigitsTask(num_clients, seed=seed)
    if name == "sst2-lora":
        return SST2LoRATask(num_clients, seed=seed)
    raise ValueError(f"unknown task {name!r}")

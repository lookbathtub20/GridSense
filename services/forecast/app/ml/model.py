import torch
import torch.nn as nn


class Forecaster(nn.Module):
    """Global GRU encoder + feeder embedding + direct 24-output head that also sees known-future features.
    Layer names (emb, gru, head) match the saved training weights."""

    def __init__(
        self,
        n_in: int = 9,
        n_fut: int = 7,
        n_feeders: int = 12,
        hid: int = 96,
        emb: int = 8,
        H: int = 24,
        p: float = 0.2,
    ):
        super().__init__()
        self.emb = nn.Embedding(n_feeders, emb)
        self.gru = nn.GRU(n_in + emb, hid, num_layers=2, batch_first=True, dropout=p)
        self.head = nn.Sequential(
            nn.Linear(hid + emb + H * n_fut, 256),
            nn.ReLU(),
            nn.Dropout(p),
            nn.Linear(256, H),
        )

    def forward(self, x: torch.Tensor, fut: torch.Tensor, fid: torch.Tensor) -> torch.Tensor:
        e = self.emb(fid)
        out, _ = self.gru(torch.cat([x, e[:, None, :].expand(-1, x.size(1), -1)], -1))
        return self.head(torch.cat([out[:, -1], e, fut.flatten(1)], -1))

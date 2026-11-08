from torch import nn
from torch.nn import init


class MLPClassificationHead(nn.Module):
    """Produce classification logits with a multilayer perceptron."""

    def __init__(self, hidden: int, num_labels: int, dropout=0.3):
        super(MLPClassificationHead, self).__init__()
        self.net = nn.Sequential(
            nn.LayerNorm(hidden),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden // 2, num_labels),
        )
        self.__init_weights()

    def __init_weights(self):
        for m in self.net.modules():
            if isinstance(m, nn.Linear):
                init.kaiming_uniform_(m.weight, nonlinearity="relu")
                if m.bias is not None:
                    init.constant_(m.bias, 0)

    def forward(self, x):
        """Compute classification logits from input features."""
        return self.net(x)

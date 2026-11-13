import pytest
import torch

from lang3s.ml.layer.attention import FastLocalWindowAttention, LocalWindowAttention


@pytest.mark.parametrize("attn_cls", [FastLocalWindowAttention, LocalWindowAttention])
def test_attention_shape_and_no_nan(attn_cls):
    layer = attn_cls(hidden_size=8, num_heads=2, window_radius=2, dropout=0.0)
    x = torch.randn(2, 6, 8)
    out = layer(x)
    assert out.shape == (2, 6, 8)
    assert not torch.isnan(out).any()
    assert not torch.isinf(out).any()


@pytest.mark.parametrize("attn_cls", [FastLocalWindowAttention, LocalWindowAttention])
def test_attention_with_padding_mask(attn_cls):
    layer = attn_cls(hidden_size=8, num_heads=2, window_radius=2, dropout=0.0)
    x = torch.randn(2, 6, 8)
    mask = torch.tensor(
        [
            [True, True, True, True, False, False],
            [True, True, True, False, False, False],
        ]
    )
    out = layer(x, mask=mask)
    assert out.shape == (2, 6, 8)
    assert not torch.isnan(out).any()
    assert not torch.isinf(out).any()


def test_fast_local_window_attention_no_boundary_wrap_around():
    # Sequence of length 5, window_radius = 2
    # Token 0 window should strictly look at positions 0, 1, 2.
    # It must NOT attend to positions 3 or 4 via torch.roll circular wrap-around!
    hidden_size = 4
    layer = FastLocalWindowAttention(hidden_size=hidden_size, num_heads=1, window_radius=2, dropout=0.0)
    layer.eval()

    # Identity projections to observe raw attention patterns directly
    with torch.no_grad():
        layer.q_proj.weight.copy_(torch.eye(hidden_size))
        layer.k_proj.weight.copy_(torch.eye(hidden_size))
        layer.v_proj.weight.copy_(torch.eye(hidden_size))
        layer.out_proj.weight.copy_(torch.eye(hidden_size))

    x = torch.randn(1, 5, hidden_size)

    # Make token 4 uniquely distinct and extreme
    x[0, 4] = 1000.0

    # If token 0 wrapped around and attended to token 4, out[0, 0] would be dominated by token 4
    out_no_mask = layer(x, mask=None)
    assert out_no_mask[0, 0, 0].item() < 100.0, "Token 0 attended to wrapped token 4 without mask!"

    # Also test with an all-True mask (which previously failed to prevent roll wrap-around)
    mask_all_true = torch.ones(1, 5, dtype=torch.bool)
    out_with_mask = layer(x, mask=mask_all_true)
    assert out_with_mask[0, 0, 0].item() < 100.0, "Token 0 attended to wrapped token 4 with mask!"


def test_fast_and_local_attention_equivalence():
    hidden_size = 8
    num_heads = 2
    r = 2
    fast = FastLocalWindowAttention(hidden_size=hidden_size, num_heads=num_heads, window_radius=r, dropout=0.0)
    local = LocalWindowAttention(hidden_size=hidden_size, num_heads=num_heads, window_radius=r, dropout=0.0)
    fast.eval()
    local.eval()

    # Share projection weights
    with torch.no_grad():
        local.q_proj.weight.copy_(fast.q_proj.weight)
        local.k_proj.weight.copy_(fast.k_proj.weight)
        local.v_proj.weight.copy_(fast.v_proj.weight)
        local.out_proj.weight.copy_(fast.out_proj.weight)

    x = torch.randn(2, 6, hidden_size)
    out_fast = fast(x)
    out_local = local(x)

    assert torch.allclose(out_fast, out_local, atol=1e-5)

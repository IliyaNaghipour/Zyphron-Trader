import math

from core.indicators import chop, ker, tv_ema, tv_pivothigh, tv_pivotlow, tv_rma, tv_tr, tv_adx


def test_tv_rma_reference_value():
    tr = [635.39, 1053.91, 814.65, 1185.59, 1577.59, 617.65, 752.83, 548.00]
    out = tv_rma(tr, 7)
    assert out[6] is not None
    assert abs(out[6] - 948.23) <= 0.01
    assert all(v is None for v in out[:6])


def test_tv_pivothigh_reference():
    out = tv_pivothigh([10, 12, 12, 11, 10], 2, 2)
    assert out[4] == 12
    assert out[:4] == [None] * 4


def test_tv_pivotlow_symmetry():
    out = tv_pivotlow([10, 8, 8, 9, 10], 2, 2)
    assert out[4] == 8


def test_ema_seed_is_sma():
    src = [1.0, 2.0, 3.0, 4.0, 5.0]
    out = tv_ema(src, 3)
    assert out[2] == 2.0 and out[1] is None
    assert math.isclose(out[3], 0.5 * 4 + 0.5 * 2.0)


def test_tr_bar0():
    assert tv_tr([10.0, 11.0], [8.0, 9.0], [9.0, 10.0])[0] == 2.0


def test_chop_ker_zero_guards():
    flat = [5.0] * 20
    assert chop(flat, flat, flat, 14)[-1] == 100.0
    assert ker(flat, 10)[-1] == 0.0


def test_adx_runs_and_bounded():
    h = [100 + i * 0.5 + (i % 3) for i in range(80)]
    l = [x - 1.0 for x in h]
    c = [x - 0.4 for x in h]
    out = tv_adx(h, l, c, 14)
    vals = [v for v in out if v is not None]
    assert vals and all(0 <= v <= 100 for v in vals)

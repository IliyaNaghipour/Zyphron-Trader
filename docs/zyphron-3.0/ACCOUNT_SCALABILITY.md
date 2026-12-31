# Account Scalability (11 Reference Tiers, XAUUSD @$3,600, $5 SL)
| Equity | Adaptive Tier | Lot | Min-Lot Risk $ | Min-Lot Risk % | Allowed (Cap) | Margin Util % | Suitability |
|---:|---|---:|---:|---:|---|---:|---|
| `$50` | `MICRO` | `0.01` | `$5.00` | `10.00%` | `False` | `72.0%` | `INFEASIBLE_STD_XAU` |
| `$100` | `MICRO` | `0.01` | `$5.00` | `5.00%` | `False` | `36.0%` | `CONSTRAINED_MICRO` |
| `$250` | `MICRO` | `0.01` | `$5.00` | `2.00%` | `False` | `14.4%` | `CONSTRAINED_MICRO` |
| `$500` | `SMALL` | `0.01` | `$5.00` | `1.00%` | `True` | `7.2%` | `VIABLE_SMALL` |
| `$1,000` | `STANDARD` | `0.02` | `$5.00` | `0.50%` | `True` | `7.2%` | `OPTIMAL_STANDARD` |
| `$2,500` | `STANDARD` | `0.05` | `$5.00` | `0.20%` | `True` | `7.2%` | `OPTIMAL_STANDARD` |
| `$5,000` | `STANDARD` | `0.10` | `$5.00` | `0.10%` | `True` | `7.2%` | `OPTIMAL_STANDARD` |
| `$10,000` | `STANDARD` | `0.20` | `$5.00` | `0.05%` | `True` | `7.2%` | `OPTIMAL_STANDARD` |
| `$25,000` | `STANDARD` | `0.50` | `$5.00` | `0.02%` | `True` | `7.2%` | `HIGH_CAPACITY` |
| `$50,000` | `STANDARD` | `1.00` | `$5.00` | `0.01%` | `True` | `7.2%` | `HIGH_CAPACITY` |
| `$100,000` | `STANDARD` | `2.00` | `$5.00` | `0.01%` | `True` | `7.2%` | `HIGH_CAPACITY` |

## Illustrative Scenario: `$50 -> $300` in 1 Month (`+500%`)
- Required monthly return: **`500.0%`**
- Required daily compounded return: **`8.49%/day`**
- Implied risk per trade at `+0.25R` expectancy (20 trades/mo): **`~35.84%/trade`**
- Assessment: **`EXTREME_RUIN_RISK`** — 500% monthly growth requires ~8.5% compounded daily return or ~35% risk/trade at +0.25R expectancy. Not sustainable without extreme probability of total account ruin. Risk controls MUST NOT be relaxed to chase this target.

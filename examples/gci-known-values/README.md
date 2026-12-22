# GCI Known Values

This example uses the documented three-grid data set from `scripts/gci.py` and `tests/test_scripts.py`.

Input:

| Grid | h | QoI |
|---|---:|---:|
| fine | 1.0 | 305.20 |
| medium | 2.0 | 306.10 |
| coarse | 4.0 | 308.50 |

Run from the repository root:

```bash
python scripts/gci.py 1.0 305.20 2.0 306.10 4.0 308.50
```

Expected key values:

- observed order `p ~= 1.415`
- Richardson extrapolated value `f_exact ~= 304.66`
- fine-grid GCI `~= +/- 0.675` (`0.221%`)
- asymptotic ratio `~= 0.997` (flagged as degenerate because `r21 == r32` reduces AR algebraically to `|f1/f2|`; supply `--formal-order` or `--grid4` to confirm asymptotic-range behavior)
- verdict `WARN` with fail-closed exit code `3` (only corroborated `PASS` exits `0`)

This is a calculator example, not a solver benchmark. It proves the GCI helper and the equal-`r` asymptotic-ratio
degeneracy warning around mesh-independence arithmetic.

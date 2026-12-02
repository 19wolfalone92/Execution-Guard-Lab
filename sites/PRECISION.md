# Numeric interoperability — candidate 1.0.4

Inputs remain JSON numbers, bounded to +/- 10^12 by the existing math schema. The four allowed operations remain add, subtract, multiply and divide. Non-finite input is rejected; division by zero remains a tool error. General fractional arithmetic is binary64, not decimal or rational arithmetic.

For exact addition, subtraction and multiplication of integral operands, the guest uses Python integers. When the exact magnitude exceeds 2^53-1, the existing optional `exact_integer` field contains the full signed decimal digits. Integral-valued decimal/exponent inputs are treated equivalently for these wide results; ordinary fractional operations, division, and signed zero are unchanged.

The Worker preserves the original integer lexeme within the signed 64-bit range. Outside it, the Worker emits the same decimal digits followed by `e0`, a JSON numeric token representing exactly the same mathematical value, and retains `exact_integer`. This avoids requiring a signed/unsigned integer decoder to hold a wider token. The result field is still a JSON number; binary64 and other limited-precision consumers must use the exact string for exact comparisons and subsequent calculations. Both MCP `content` and `structuredContent` carry the same payload. Inconsistent exact-string/number output fails closed.

Examples (request_id omitted):

```json
{"result":999999999998000000000001e0,"exact_integer":"999999999998000000000001"}
{"result":1000000000000000000000000e0,"exact_integer":"1000000000000000000000000"}
```

The candidate tests verify the decimal token with Python Decimal, exact string with independent integer arithmetic and the numeric projection with binary64 rounding. The previous observed production failures at +2^64 and below -2^63 localize the problem downstream of the verified guest/Worker path, consistent with a bounded integer decoder. The precise hosted decoder implementation has not been inspected. The new representation is locally qualified, but must be verified via the real Sites Gateway and normal ChatGPT before release.

`time_series_analyze` uses exact power-of-two scaling for long float/mixed windows: each input binary64 value is represented by its exact integer ratio, sums are rolled in integer space, and each result is rounded only once. The existing per-window integer/float result coercion is preserved. Causality, bounds and schema are unchanged. This does not imply exact decimal interpretation of arbitrary fractional input.

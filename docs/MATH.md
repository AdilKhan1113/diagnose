# The maths behind Diagnose

This page explains every formula the engine uses, the assumptions behind them, and where those assumptions are weakest. The worked examples at the end are checked by `tests/test_belief.py` and `tests/test_infogain.py` to 1e-12.

Notation: `H` is the set of possible causes (hypotheses) `h`. `t` is a test, `o` one of its outcomes. `P(h)` is the current belief, and `P(o | h)` is the likelihood table in `knowledge/tests.yaml`.

## 1. Bayes' theorem: updating the belief

After observing outcome `o` of test `t`:

```
                P(o | h) · P(h)
P(h | o) = ───────────────────────────
            Σ_h' P(o | h') · P(h')
```

The numerator says how well `h` predicted what we saw, weighted by how plausible `h` was beforehand. The denominator `P(o)` is the same for every hypothesis, so it just rescales the result to sum to 1. Updating with one result and then another is the same as updating with both at once, and the order does not matter (see the property test `test_update_order_does_not_matter`).

### Log space and log-sum-exp

Probabilities are stored as `log P(h)`. A product of many likelihoods below 1 underflows to `0.0` in floating point: `0.001^400 = 1e-1200`, which a double can't represent. A sum of logarithms (`400 × −6.9`) is no problem. The update becomes:

```
log P(h | o) = log P(o | h) + log P(h) − logsumexp_h'( log P(o | h') + log P(h') )

logsumexp(x) = m + log Σ exp(x_i − m),   m = max_i x_i
```

Subtracting the maximum before exponentiating means the largest term is `exp(0) = 1`, so the sum can never overflow and its largest term never underflows. `test_log_space_survives_where_linear_underflows` shows a case where the linear product is exactly `0.0` and the log-space belief is still exact.

## 2. Entropy: how unsure are we?

```
H(P) = − Σ_h P(h) · log₂ P(h)        (bits; 0 · log 0 is taken as 0)
```

Fifteen equally likely causes give log₂ 15 ≈ 3.91 bits. Complete certainty gives 0 bits. One bit is the uncertainty of a fair coin.

## 3. Expected information gain: which test helps most?

Before running a test we don't know its result, but we can predict it from the current belief:

```
P(o) = Σ_h P(o | h) · P(h)
```

For each possible outcome we can compute the belief we would end up with, `P(· | o)`, and how unsure we would still be, `H(P(· | o))`. The expected information gain is the drop in entropy we expect on average:

```
IG(t) = H(P) − Σ_o P(o) · H(P(· | o))
```

**IG equals the mutual information** between the hypothesis and the test's outcome:

```
I(H; O) = Σ_h Σ_o P(h) P(o | h) log₂( P(o | h) / P(o) )
```

Mutual information is a Kullback–Leibler divergence, so it is never negative. On average, looking at evidence can't make you more uncertain, though a single surprising result can. `test_ig_is_never_negative_and_equals_mutual_information` checks both facts against an independent numpy implementation of the second formula. A test whose likelihood rows are the same for every hypothesis has `P(o | h) = P(o)`, so every log term is `log 1 = 0` and IG is exactly 0. Such a test is never chosen (`test_flat_test_is_never_chosen`).

The engine rounds IG values within 1e-12 of zero to exactly zero (floating-point noise). A value below −1e-9 raises an error, because it can only mean a bug.

## 4. Cost: information per second

Tests take different amounts of time. Twenty pings take five seconds; reading the adapter list takes half a second. The policy scores each test by

```
score(t) = IG(t) / cost(t)^λ
```

With λ = 1 (the default) the score is bits per second. λ = 0 ignores cost and picks the single most informative test. Values between 0 and 1 trade the two off. `cost` is the expected duration in seconds from `tests.yaml`.

The next test is the allowed test with the highest score, among those whose IG is at least 0.05 bits. A test below that isn't worth running, however cheap it is. A test is allowed if it hasn't run yet, its prerequisites hold (`target_site` needs a named site), it isn't opt-in or the user allowed slow tests, and its cost fits in the remaining time budget. Ties are broken by IG and then by file order, so runs are reproducible.

(An earlier version applied the 0.05-bit cut-off only to the best-scoring test. When a cheap test was nearly useless, it stopped even though a slower test was still informative. The weak-Wi-Fi demo exposed this; see DECISIONS.md.)

## 5. The stopping rule

Stop as soon as any of these is true:

1. **Confident:** the top hypothesis has posterior ≥ 0.90 (`--threshold`).
2. **Nothing useful left:** no allowed test has IG ≥ 0.05 bits, or no test is left at all.
3. **Out of time:** elapsed time ≥ the budget (60 s by default), or every remaining test costs more than the time left.

When the run stops for reason 2 or 3 below the threshold, the verdict says so in plain words. It lists the top three causes with their probabilities and how a person can confirm each one by hand.

## 6. The likelihood floor

No likelihood in the knowledge base is ever exactly 0 or 1. When the files load, every value below **0.01** is raised to 0.01, and the other values in that row are scaled down proportionally so it still sums to 1. If scaling pushes another value below the floor, that value is pinned too, and this repeats until stable (`apply_floor`).

**Why:** if `P(o | h) = 0` and we observe `o`, Bayes sets `P(h | o) = 0`, which in log space is −∞. No later evidence can ever bring `h` back, because 0 times anything is 0. In a real network, results are noisy. One ping lost to Wi-Fi interference, a firewall that drops ICMP, or a parser that misreads one line of localised output would permanently rule out the true cause. With a floor of 0.01, a single contradicting result multiplies a hypothesis's odds by at most about 1/99. That is a strong push, but later evidence can still overturn it.

Example: the row `(up: 1.0, down: 0.0, inconclusive: 0.0)` becomes `(0.98, 0.01, 0.01)`.

The floor also caps how confident a single test can make the engine. That is intentional, because no single network test is perfectly reliable.

## 7. Assumptions and where they are weakest

### Single fault

Exactly one hypothesis is true. This makes the hypotheses mutually exclusive, so the belief is one distribution over 15 causes rather than 2¹⁵ combinations. It is usually right for helpdesk triage: one thing broke. It is wrong when two faults overlap, for example a weak Wi-Fi signal *and* an ISP outage. Diagnose then reports whichever single cause best explains all the evidence, usually the more upstream one, and its confidence may be lower than usual. A noisy-OR or multi-fault model is future work. This limitation is stated in the app's Limits section.

### Conditional independence

Test results are treated as independent *given the cause*. Under that assumption the likelihood of several results is the product of their individual likelihoods. That isn't exactly true. Where it is weakest:

- `ping_public_ip` and `loss_latency` both ping public addresses. If ICMP is filtered, both are affected together. To limit double counting, `loss_latency` reports `inconclusive` when nothing replies. That case means "no path", which is `ping_public_ip`'s job, not a quality reading.
- `captive_check`, `https_check`, `clock_check` and `target_site` all need DNS and HTTP to work. Under `dns_failure` they fail together for one shared reason, and multiplying their likelihoods counts that reason several times. In practice the policy limits the damage: once DNS is suspected, these tests have low IG and are rarely chosen, because they predict the same outcome for every plausible cause.
- `ip_config` and `subnet_sanity` read the same adapter settings. `ip_config` deliberately leaves "gateway outside subnet" to `subnet_sanity` to keep the overlap small.

The effect of these violations is overconfidence on clusters of correlated failures. The Fault Lab is where this shows up honestly, because its results are not generated from the model.

### One table per operating system

Some likelihoods depend on the OS. When DHCP fails, Windows and macOS self-assign a 169.254.x.x address, while most Linux systems are left with none. Linux also refuses a default route to a gateway outside the subnet, and Windows accepts it. `tests.yaml` can override individual rows per OS (`os_likelihoods`), and a session uses its own OS's table. The simulator samples an OS for each case (70% Windows, 20% macOS, 10% Linux) and draws outcomes from that OS's table. The Fault Lab found the need for this; see DECISIONS.md.

### Fixed costs

Costs are expected durations, with a separate value for a system where a test is much slower (`os_cost`). Real durations depend on the outcome: a failed ping waits for its timeouts, so failures are slower than successes. A belief-weighted expected cost, `Σ_o P(o) · duration(o)`, would be more accurate. That is future work.

## 8. Worked examples (golden tests)

These are small enough to check by hand. The tests compare the engine's results with these numbers to 1e-12.

### Example 1: two causes, one test

Prior `P(A) = 0.7`, `P(B) = 0.3`. Test `T` has outcomes `x`, `y` with `P(x | A) = 0.9` and `P(x | B) = 0.2`.

```
P(x) = 0.7·0.9 + 0.3·0.2 = 0.63 + 0.06 = 0.69        P(y) = 0.31

Observe x:  P(A | x) = 0.63 / 0.69 = 21/23 ≈ 0.913043478261
            P(B | x) = 0.06 / 0.69 =  2/23 ≈ 0.086956521739
Observe y:  P(A | y) = 0.07 / 0.31 =  7/31 ≈ 0.225806451613
            P(B | y) = 0.24 / 0.31 = 24/31 ≈ 0.774193548387

H(prior)      = −0.7 log₂ 0.7 − 0.3 log₂ 0.3            = 0.881290899231
H(P | x)      = H(21/23, 2/23)                           = 0.426228656998
H(P | y)      = H(7/31, 24/31)                           = 0.770629069364
Expected H    = 0.69 · 0.426228656998 + 0.31 · 0.770629069364 = 0.532992784832
IG(T)         = 0.881290899231 − 0.532992784832          = 0.348298114399 bits
```

### Example 2: three causes, a test that can't separate two of them

Uniform prior over `A`, `B`, `C`. `T` has outcomes `a`, `b` with rows `A: (0.8, 0.2)`, `B: (0.8, 0.2)`, `C: (0.1, 0.9)`.

```
P(a) = (0.8 + 0.8 + 0.1) / 3 = 0.5667            P(b) = 0.4333
P(· | a) = (8/17, 8/17, 1/17)    H = 1.263933429486
P(· | b) = (2/13, 2/13, 9/13)    H = 1.198183947912
IG(T) = log₂ 3 − (0.5667 · 1.263933429486 + 0.4333 · 1.198183947912)
      = 1.584962500721 − 1.235441987470 = 0.349520513251 bits
```

Even a perfect result could never tell `A` from `B`, so IG is far below the 1.58 bits of total uncertainty.

### Example 3: two tests in a row

Prior `(0.5, 0.3, 0.2)`. Observe `x` with `P(x | ·) = (0.9, 0.5, 0.1)`, then `z` with `P(z | ·) = (0.2, 0.6, 0.7)`.

```
unnormalised: (0.5·0.9·0.2, 0.3·0.5·0.6, 0.2·0.1·0.7) = (0.09, 0.09, 0.014)
sum = 0.194   →   posterior = (45/97, 45/97, 7/97) ≈ (0.463917525773, 0.463917525773, 0.072164948454)
```

### Example 4: why cost matters

Two allowed tests: `ping_public_ip` with IG 0.40 bits at 2.0 s, and `link_status` with IG 0.25 bits at 0.5 s. With λ = 1 the scores are 0.20 and 0.50 bits per second, so `link_status` runs first even though it is less informative. With λ = 0, `ping_public_ip` runs first.

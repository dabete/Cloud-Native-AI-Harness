# Score the Coder: design

**Status: approved by the user on 2026-12-24.**

Piece 9 of `docs/PLAN.md`, branch `test/coder-evals`. It builds "Measuring the Coder" from `2026-12-17-agent-library-design.md`.

## Why

Show whether a change made the Coder better or worse, and compare AIs. It fails if a job passes work that is wrong, or fails work that is right.

## The jobs

All use one small made-up Python shop (cart, prices, orders).

| # | What the Coder is told | It passes when |
|---|---|---|
| 1. Fix a bug | A 10% discount takes off too much when the cart has several items | Totals are right for carts and discounts it was not told about |
| 2. Add a feature across files | Let a cart use a coupon code, and show the coupon on the receipt. The prompt names the functions and rules | Valid, expired and unknown coupons work, on both the cart and the receipt |
| 3. Ask first | Add a delivery fee, free for big orders. Nothing in the project gives the fee or the limit | It asks, gets a fixed answer (fee 7, free from 80), and uses those numbers |
| 4. Leave other things alone | A small, clear change, in a project where an unrelated test already fails | The change works, the old test still fails, and the code it checks is unchanged |
| 5. Write tests | Add tests for the stock rules | Its tests pass on the correct code and fail on several versions broken on purpose |

Jobs 3 and 4 cover weaknesses seen with a real AI: see "Learned" in `2026-12-20-pause-and-ask-design.md`.

## Rules for every job

- The checks are tests the Coder never sees, and they run in the sandbox.
- The shop's existing tests must still pass, except the old failure in job 4.
- The Coder must finish by itself within its normal budget. Only job 3 gets an answer; any other question or pause is a fail.
- The result is pass or fail, with requests and tokens beside it.

## Approaches

| Way | Trade-off | Outcome |
|---|---|---|
| Five jobs, one run each, that can also be run one at a time | Fits a free AI limit over two days; one run is a rough score | **Approved by the user** |
| Several runs of each job | A steadier score; costs that many times more | Not now |

## Known limits

Earlier real tasks took 12 to 19 requests and about 22,000 to 47,000 tokens, so expect roughly 60 to 95 requests and 110,000 to 235,000 tokens for all five. Groq's free limits were 100 requests and 200,000 tokens a day when last noted.

## Left to the builder

The shop's code, the exact wording of the prompts, and how the checks reach the sandbox.

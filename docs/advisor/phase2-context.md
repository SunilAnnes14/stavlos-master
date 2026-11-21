# Phase 2 plan (context sent to advisor)
Net = FinalExpectedValue(gross, after price impact, before LP fees) - Initial - TradingFees - Gas - OtherCosts(MEV/sandwich buffer bps).
Quotes computed from validated snapshot reserves with CPMM math (net/no-fee/mid outputs, so fees and impact are separable).
Scanners: triangular cycles USDC->A->B->USDC, cross-pool same-pair 2-hop cycles, long-only momentum (expected move = continuation * lookback return, capped; round-trip exit costs included).
Eligibility: net >= min USD and >= min bps; quote age <= max; fresh adapter re-quote at execution must still pass.
Regime rules v1: UNRELIABLE data -> pause; extreme vol -> pause; high vol -> atomic-only, half size; trend -> momentum allowed; range -> atomic-only.

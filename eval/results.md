# Evaluation Results — RoutineMatch AI vs. Naive Baseline

Evaluated on **20 benchmark profiles** (`eval/test_cases.json`), including owned catalog & custom products, allergy/pregnancy constraints, retinol/acid conflict traps, free-text semantic queries, and dynamic budget shifts.

| Metric | Naive Baseline | RoutineMatch AI | Delta |
|---|---:|---:|---:|
| Budget Compliance Rate | 100.0% | **100.0%** | +0.0% |
| Catalog Grounding Rate | 100.0% | **100.0%** | +0.0% |
| Profile & Avoidance Precision | 85.0% | **100.0%** | +15.0% |
| Goal Coverage Recall | 63.3% | **100.0%** | +36.7% |
| Ingredient Safety Rate (0 High Conflicts) | 90.0% | **100.0%** | +10.0% |
| Owned-Product Integration Rate ($0 Reuse) | 0.0% | **100.0%** | +100.0% |
| Budget-Shift Adaptation Rate | 100.0% | **100.0%** | +0.0% |

## Per-Case Diagnostic Breakdown (RoutineMatch AI)

| Case | Budget OK | Compatibility | Goal Recall | Conflict-Free | Owned Reuse | Budget Shift |
|---|:---:|---:|---:|:---:|---:|:---:|
| `case-01` Student oily acne + dandruff tight budget | PASS | 100% | 100% | PASS | — | PASS |
| `case-02` Dry sensitive fragrance-free complete skincare | PASS | 100% | 100% | PASS | — | PASS |
| `case-03` Owned catalog Retinol + anti-aging/brightening conflict test | PASS | 100% | 100% | PASS | 100% | PASS |
| `case-04` Owned custom free-text Retinol + Cleanser | PASS | 100% | 100% | PASS | 100% | PASS |
| `case-05` Pregnancy-safe brightening & anti-aging (explicit flag) | PASS | 100% | 100% | PASS | — | — |
| `case-06` Pregnancy-safe inferred purely from free-text concerns | PASS | 100% | 100% | PASS | — | — |
| `case-07` Bleached color-treated curly hair sulfate-free | PASS | 100% | 100% | PASS | — | PASS |
| `case-08` Fungal-acne safe oily skincare routine | PASS | 100% | 100% | PASS | — | — |
| `case-09` Fine thinning hair volume + hair growth | PASS | 100% | 100% | PASS | — | PASS |
| `case-10` Alcohol-free oily combination skincare with SPF | PASS | 100% | 100% | PASS | — | — |
| `case-11` Ultra-tight combined budget ($25) stress test | PASS | 100% | 100% | PASS | — | — |
| `case-12` Owned Sunscreen + Shampoo frees budget for treatments | PASS | 100% | 100% | PASS | 100% | PASS |
| `case-13` Owned Benzoyl Peroxide Wash — avoid Retinol & Vit C same-window clash | PASS | 100% | 100% | PASS | 100% | — |
| `case-14` Premium generous budget ($150) full skincare + haircare | PASS | 100% | 100% | PASS | — | PASS |
| `case-15` Sensitive eczema-prone minimalist skin + scalp | PASS | 100% | 100% | PASS | — | — |
| `case-16` Owned Glycolic Acid Toner — prevent Retinol stacking conflict | PASS | 100% | 100% | PASS | 100% | — |
| `case-17` Free-text semantic RAG only (minimal explicit goals) | PASS | 100% | 100% | PASS | — | — |
| `case-18` Silicone-free curly moisture & hydration | PASS | 100% | 100% | PASS | — | PASS |
| `case-19` Owned Moisturizer + Conditioner mid-budget boost | PASS | 100% | 100% | PASS | 100% | — |
| `case-20` Zero-budget with owned essentials sanity check | PASS | 100% | 100% | PASS | 100% | — |

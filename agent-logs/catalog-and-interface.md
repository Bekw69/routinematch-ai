# Catalog and interface session

Claude implemented this session for @Bekw69 after a live audit of the running app.

The audit found stale cached assets, a medicated shampoo in an empty questionnaire, extras displacing sunscreen on small budgets, page scrolling behind dialogs and cramped product cards. Product data came from Kaspi.kz search and product pages opened in a browser. Prices and availability change, so they should be rechecked before a demonstration.

A first version allowed salicylic acid for the face when only dandruff was mentioned. The rule now depends on the area of use. Card spacing was set with a grid gap that Chromium ignores inside `<details>`, which a screenshot revealed; margins replaced it.

Checked with pytest, the 20-case benchmark and Chromium at 1200 and 375 px. The assistant's Ollama replies were not retested after the prompt change.

# Skin tone and phototype from a selfie

Request: people will not answer long questions; read the skin from a selfie instead. A 99% accurate local model is not realistic, so we agreed on: selfie → tone in the browser, one tap about the sun, phototype from both, more protection when unsure.

Done:
- `frontend/selfie.js`: skin mask in the central oval, CIELAB median, ITA° → six tones; table tone × answer → phototype I–VI; refusals for no skin, dark and overexposed photos; canvas cleared after saving.
- Profile row "Тон кожи и фототип" and a block in step 2 of the questionnaire; `PUT /api/workspace/phototype` rebuilds the plan.
- Optimizer: phototype ≤ 2 takes sunscreen with SPF ≥ 50; reasons by phototype; a note when the own sunscreen is weaker.
- Texts in Russian, English and Kazakh.

Checked: `tests/test_phototype.py` (tones on solid colours, refusals, table, SPF 50, API without a photo), full pytest, eval, browser run with synthetic photos (light, dark, blue, white) in ru/en/kk, light/dark, 390 and 1280 px: no request carries the photo, no overflow, no small targets.

Not checked: real selfies across cameras and skin tones. The tone bands are the published ITA° bands; agreement with a dermatologist's phototype is unknown.

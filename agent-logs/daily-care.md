# Daily care

Claude added the "Today" section, purchases, cheaper analogues and memory on behalf of the project team.

Found and fixed while testing:

- "медь" (copper) was read as "мёд" (honey), because short stems matched any word that starts with them.
- An entry with two allergens, "ниацинамид и ланолин", matched nothing until phrases were split.
- Analogues by shared purpose alone suggested retinol instead of vitamin C.
- After a purchase the new product looked unused today although its predecessor was already marked.

Checked with pytest, the evaluation set and Chrome at 1280 and 375 px. Replies of the Ollama model with the memory context were not checked.

## Audience filter and tools

Found by looking at product photos side by side: one women's deodorant had a picture of the men's version, and one women's deodorant was marked as unisex.

Open-Meteo, Open Beauty Facts and the vision model were replaced with stand-ins in tests and in the browser check, because the development environment cannot reach them. Their real answers still have to be checked on a computer with internet access.

## Review of savings, assistant, navigation and privacy

The findings came from the project owner. Each one was reproduced before it was changed. On the previous commit 38 of the 49 new tests about money and intent fail.

Browser checks ran in Chrome at 350, 512 and 1280 px with test data: Back, Forward, reload, unsaved profile, keyboard, all dialogs, and a page filled with HTML in every user field. They found one more error: the catalog was 24 px wider than its window at 350 px.

Not checked: Safari, Firefox, a real phone, a screen reader, and the answers of the real language model.
